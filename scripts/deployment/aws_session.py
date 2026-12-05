"""Bridge AWS CLI browser login to Terraform without copying temporary credentials."""
from __future__ import annotations

import argparse
import configparser
import json
import os
import shutil
import sys
from pathlib import Path

import boto3
from botocore.config import Config

ACCOUNT = "238913834779"
REGION = "us-east-1"
LOGIN_PROFILE = "sistec-login"
PROCESS_PROFILE = "sistec-session"


def find_cli() -> Path:
    found = shutil.which("aws")
    candidates = [Path(found)] if found else []
    for variable, suffix in (("ProgramFiles", "Amazon/AWSCLIV2/aws.exe"),
                             ("LOCALAPPDATA", "Programs/Amazon/AWSCLIV2/aws.exe")):
        if os.environ.get(variable):
            candidates.append(Path(os.environ[variable]) / suffix)
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise RuntimeError("Install AWS CLI v2 and complete aws login --profile sistec-login")


def credential_command(executable: Path, login_profile: str) -> str:
    cli = str(executable)
    if os.name == "nt":
        # The Go SDK invokes credential_process through cmd.exe. A short path
        # avoids incompatible quoting of Program Files across Go and Python SDKs.
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetShortPathNameW(cli, buffer, len(buffer)) and " " not in buffer.value:
            cli = buffer.value
    command = cli if " " not in cli else f'"{cli}"'
    return f'{command} configure export-credentials --profile {login_profile} --format process'


def write_config(path: Path, parser) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(path.name + ".sistec-pending")
    with temporary.open("x", encoding="utf-8", newline="\n") as stream:
        parser.write(stream)
    temporary.chmod(0o600)
    temporary.replace(path)


def configure_bridge(config_path: Path, executable: Path) -> None:
    parser = configparser.RawConfigParser()
    if config_path.exists():
        parser.read(config_path, encoding="utf-8-sig")
    login = "profile " + LOGIN_PROFILE
    if not parser.has_section(login) or not parser.has_option(login, "login_session"):
        raise RuntimeError("Complete aws login --profile sistec-login first")
    section = "profile " + PROCESS_PROFILE
    desired = {"region": REGION, "credential_process": credential_command(executable, LOGIN_PROFILE)}
    if parser.has_section(section):
        existing = dict(parser.items(section))
        if existing == desired:
            return
        previous = {"region": REGION, "credential_process":
                    f'"{executable}" configure export-credentials --profile {LOGIN_PROFILE} --format process'}
        if existing and existing != previous:
            raise RuntimeError("sistec-session already has a different configuration; review it explicitly")
    else:
        parser.add_section(section)
    for key, value in desired.items():
        parser.set(section, key, value)
    write_config(config_path, parser)


def configure_operator_profiles(config_path: Path, executable: Path) -> None:
    parser = configparser.RawConfigParser()
    if config_path.exists():
        parser.read(config_path, encoding="utf-8-sig")
    login = "profile sistec-operator-login"
    if not parser.has_section(login):
        parser.add_section(login)
        parser.set(login, "region", REGION)
    profiles = {
        "profile sistec-operator-session": {"region": REGION, "credential_process": credential_command(executable, "sistec-operator-login")},
        "profile sistec-terraform": {"region": REGION,
            "role_arn": f"arn:aws:iam::{ACCOUNT}:role/sistec-campaign-terraform",
            "source_profile": "sistec-operator-session", "duration_seconds": "3600", "role_session_name": "sistec-terraform"},
    }
    for section, desired in profiles.items():
        if parser.has_section(section):
            if dict(parser.items(section)) != desired:
                raise RuntimeError("An operator profile has a different configuration; it was not overwritten")
        else:
            parser.add_section(section)
            for key, value in desired.items():
                parser.set(section, key, value)
    write_config(config_path, parser)


def check_session(profile: str = PROCESS_PROFILE) -> dict:
    session = boto3.Session(profile_name=profile, region_name=REGION)
    identity = session.client("sts", config=Config(connect_timeout=5, read_timeout=15,
        retries={"mode": "standard", "total_max_attempts": 2})).get_caller_identity()
    if identity["Account"] != ACCOUNT:
        raise RuntimeError("The authenticated AWS account is not the approved account")
    if profile == "sistec-terraform" and not identity["Arn"].startswith(f"arn:aws:sts::{ACCOUNT}:assumed-role/sistec-campaign-terraform/"):
        raise RuntimeError("Terraform must use the dedicated provisioning role")
    credentials = session.get_credentials()
    expires = getattr(credentials, "_expiry_time", None)
    return {"account": identity["Account"], "arn": identity["Arn"], "region": REGION,
            "profile": profile, "credential_source": credentials.method,
            "expires_at": expires.isoformat() if expires else None,
            "root_identity": identity["Arn"].endswith(":root")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--configure", action="store_true")
    parser.add_argument("--profile", default=PROCESS_PROFILE)
    parser.add_argument("--prepare-operator", action="store_true")
    args = parser.parse_args()
    try:
        if args.configure:
            configure_bridge(Path(os.environ.get("AWS_CONFIG_FILE", str(Path.home() / ".aws/config"))), find_cli())
        if args.prepare_operator:
            configure_operator_profiles(Path(os.environ.get("AWS_CONFIG_FILE", str(Path.home() / ".aws/config"))), find_cli())
        print(json.dumps(check_session(args.profile)))
    except Exception as error:
        # Credential provider failures can contain sensitive process output.
        print(f"AWS session verification failed ({type(error).__name__}). Check the browser login/profile; no credentials were printed.", file=sys.stderr)
        sys.exit(1)
