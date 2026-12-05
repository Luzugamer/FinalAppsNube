"""Release format and verification shared by CI and the EC2 deployment agent."""
from __future__ import annotations

import hashlib
import json
import re
import tarfile
from pathlib import Path, PurePosixPath

COMMIT = re.compile(r"[0-9a-f]{40}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
SERVICES = {"backend", "gateway", "edge", "redis", "prometheus", "grafana", "node-exporter"}
MAX_EXPANDED_BYTES = 5 * 1024**3


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def extract_verified(archive: Path, destination: Path, expected: str, commit: str) -> dict:
    if not COMMIT.fullmatch(commit) or not DIGEST.fullmatch(expected):
        raise ValueError("Invalid release identity")
    if digest(archive) != expected:
        raise ValueError("Release checksum mismatch")
    # Inspect every entry before writing anything. Never trust archive paths or links.
    with tarfile.open(archive, "r:gz") as source:
        members = source.getmembers()
        names = set()
        size = 0
        for member in members:
            path = PurePosixPath(member.name)
            if (not member.isfile() or path.is_absolute() or ".." in path.parts
                    or "\\" in member.name or ":" in member.name
                    or path.as_posix() != member.name or member.name in names):
                raise ValueError("Unsafe or duplicate release entry")
            names.add(member.name)
            size += member.size
        if size > MAX_EXPANDED_BYTES or len(members) > 1000:
            raise ValueError("Release exceeds extraction limits")
        manifest_entry = source.extractfile("manifest.json")
        manifest = json.load(manifest_entry)
        validate_manifest(manifest, commit, names)
        destination.mkdir(parents=True, exist_ok=False)
        for member in members:
            path = destination / member.name
            path.parent.mkdir(parents=True, exist_ok=True)
            for parent in path.parents:
                if parent == destination:
                    break
                parent.chmod(0o755)
            with source.extractfile(member) as incoming, path.open("xb") as output:
                while chunk := incoming.read(1024 * 1024):
                    output.write(chunk)
            path.chmod(0o644) # Public configuration, readable by nonroot observer containers.
    for name, checksum in manifest["files"].items():
        if digest(destination / name) != checksum:
            raise ValueError("Release member checksum mismatch")
    return manifest


def validate_manifest(manifest: dict, commit: str, names: set[str]) -> None:
    if manifest.get("format") != 1 or manifest.get("commit") != commit:
        raise ValueError("Unexpected release manifest")
    if set(manifest.get("images", {})) != SERVICES:
        raise ValueError("Release must include the approved application and monitoring images")
    for image in manifest["images"].values():
        if not isinstance(image, dict) or not re.fullmatch(r"[a-z0-9][a-z0-9./:_-]*", image.get("tag", "")):
            raise ValueError("Invalid image tag")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image.get("id", "")):
            raise ValueError("Invalid immutable image ID")
    if set(manifest.get("files", {})) != names - {"manifest.json"}:
        raise ValueError("Unlisted or missing release files")
    if not all(DIGEST.fullmatch(value) for value in manifest["files"].values()):
        raise ValueError("Invalid member checksum")


def private_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(".pending")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
    temporary.chmod(0o600)
    temporary.replace(path)
