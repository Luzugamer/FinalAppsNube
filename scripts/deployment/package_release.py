"""Build a self-contained, checksummed release from already tested Docker images."""
import argparse
import json
import subprocess
import tarfile
import tempfile
from pathlib import Path

from common import COMMIT, digest

ROOT = Path(__file__).resolve().parents[2]
DEPENDENCIES = {
    "redis": "redis:7.4.7-alpine", "prometheus": "prom/prometheus:v3.5.0",
    "grafana": "grafana/grafana:12.3.0", "node-exporter": "prom/node-exporter:v1.9.1",
}


def package(commit: str, backend: str, gateway: str, edge: str, output: Path) -> dict:
    if not COMMIT.fullmatch(commit):
        raise ValueError("A full commit SHA is required")
    images = {"backend": backend, "gateway": gateway, "edge": edge, **DEPENDENCIES}
    for tag in DEPENDENCIES.values():
        subprocess.run(["docker", "pull", "--platform", "linux/amd64", tag], check=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        directory = Path(work)
        manifest = {"format": 1, "commit": commit, "images": {}, "files": {}}
        for service, tag in images.items():
            identifier = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", tag], text=True).strip()
            manifest["images"][service] = {"tag": tag, "id": identifier}
        subprocess.run(["docker", "save", "-o", str(directory / "images.tar"), *images.values()], check=True)
        includes = [ROOT / "compose.production.yml", ROOT / "compose.observability.yml",
                    ROOT / "infrastructure/deployment/compose.aws.yml", ROOT / "infrastructure/deployment/Caddyfile"]
        includes += sorted(path for component in ("prometheus", "grafana")
                           for path in (ROOT / "observability" / component).rglob("*")
                           if path.is_file() and path.suffix in {".yml", ".yaml", ".json"})
        import shutil
        for source in includes:
            target = directory / source.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                manifest["files"][path.relative_to(directory).as_posix()] = digest(path)
        (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        with tarfile.open(output, "w:gz") as archive:
            for path in sorted(directory.rglob("*")):
                if path.is_file():
                    archive.add(path, arcname=path.relative_to(directory).as_posix(), recursive=False)
    return {"commit": commit, "sha256": digest(output)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--gateway", required=True)
    parser.add_argument("--edge", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    metadata = package(args.commit, args.backend, args.gateway, args.edge, args.output)
    args.output.with_suffix(".json").write_text(json.dumps(metadata), encoding="utf-8")
    print(json.dumps(metadata))
