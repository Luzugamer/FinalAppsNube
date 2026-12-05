"""Root-owned EC2 agent. Downloads only approved release keys; never builds images."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import boto3
import psycopg2
from botocore.config import Config
from botocore.exceptions import ClientError
from psycopg2 import sql

from common import COMMIT, DIGEST, extract_verified, private_json

CONFIG = Path("/etc/sistec/infrastructure.json")
STATE = Path("/var/lib/sistec")
ENV = Path("/etc/sistec/production.env")
CA = Path("/etc/sistec/rds-global-bundle.pem")


def run(arguments: list[str], **kwargs):
    # Keep command output private: application validation errors can contain DSNs.
    try:
        return subprocess.run(arguments, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
    except subprocess.CalledProcessError as error:
        private_json(STATE / "failure-details.json", {"exit_code": error.returncode,
            "stdout": str(error.stdout), "stderr": str(error.stderr)})
        raise


def aws(service: str, cfg: dict):
    return boto3.client(service, region_name=cfg["region"], config=Config(
        connect_timeout=5, read_timeout=120, retries={"mode": "standard", "total_max_attempts": 3}))


def runtime_secrets(cfg: dict) -> dict:
    ssm = aws("ssm", cfg)
    name = cfg["parameter_name"]
    try:
        return json.loads(ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"])
    except ssm.exceptions.ParameterNotFound:
        value = {key: secrets.token_hex(32) for key in (
            "jwt", "mfa", "redis", "db_runtime", "db_migrator", "superadmin", "metrics", "grafana")}
        try:
            ssm.put_parameter(Name=name, Value=json.dumps(value), Type="SecureString", Overwrite=False)
            return value
        except ClientError as error:
            if error.response["Error"]["Code"] != "ParameterAlreadyExists":
                raise
            return json.loads(ssm.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"])


def database(cfg: dict, username: str, password: str):
    return psycopg2.connect(host=cfg["db_host"], port=5432, dbname=cfg["db_name"], user=username,
                            password=password, sslmode="verify-full", sslrootcert=str(CA), connect_timeout=10)


def prepare_roles(cfg: dict, value: dict) -> None:
    secret = aws("secretsmanager", cfg).get_secret_value(SecretId=cfg["db_secret_arn"])
    master = json.loads(secret["SecretString"])
    with database(cfg, master["username"], master["password"]) as connection:
        with connection.cursor() as cursor:
            for username, key in (("sistec_migrator", "db_migrator"), ("sistec_runtime", "db_runtime")):
                cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (username,))
                if cursor.fetchone() is None:
                    cursor.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD %s").format(sql.Identifier(username)), (value[key],))
                # Preserve credentials on subsequent releases; rotation is a separate operation.
            cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO sistec_migrator, sistec_runtime").format(sql.Identifier(cfg["db_name"])))
            cursor.execute("GRANT USAGE, CREATE ON SCHEMA public TO sistec_migrator")
            cursor.execute("GRANT USAGE ON SCHEMA public TO sistec_runtime")


def grant_runtime(cfg: dict, value: dict) -> None:
    with database(cfg, "sistec_migrator", value["db_migrator"]) as connection:
        with connection.cursor() as cursor:
            cursor.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO sistec_runtime")
            cursor.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO sistec_runtime")
            cursor.execute("REVOKE INSERT, UPDATE, DELETE ON public.alembic_version FROM sistec_runtime")
            cursor.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO sistec_runtime")
            cursor.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO sistec_runtime")


def revision(cfg: dict, value: dict) -> str | None:
    with database(cfg, "sistec_migrator", value["db_migrator"]) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('public.alembic_version')")
            if cursor.fetchone()[0] is None:
                return None
            cursor.execute("SELECT version_num FROM public.alembic_version")
            versions = cursor.fetchall()
            if len(versions) != 1:
                raise RuntimeError("Expected one migration head")
            return versions[0][0]


def backup(cfg: dict, value: dict, commit: str) -> None:
    destination = STATE / "backups" / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + commit + ".dump")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    environment = {**os.environ, "PGPASSWORD": value["db_migrator"], "PGSSLMODE": "verify-full", "PGSSLROOTCERT": str(CA)}
    run(["pg_dump", "--no-password", "--host", cfg["db_host"], "--port", "5432", "--username", "sistec_migrator",
         "--dbname", cfg["db_name"], "--format", "custom", "--no-owner", "--file", str(destination)], env=environment)
    destination.chmod(0o600)
    with destination.open("rb") as stream:
        aws("s3", cfg).put_object(Bucket=cfg["artifact_bucket"], Key="backups/" + destination.name,
                                  Body=stream, ServerSideEncryption="AES256")


def write_environment(cfg: dict, value: dict, manifest: dict) -> None:
    def url(username, key):
        return f"postgresql+psycopg2://{username}:{quote(value[key], safe='')}@{cfg['db_host']}:5432/{quote(cfg['db_name'], safe='')}"
    environment = {
        "BACKEND_IMAGE": manifest["images"]["backend"]["tag"],
        "GATEWAY_IMAGE": manifest["images"]["gateway"]["tag"],
        "EDGE_IMAGE": manifest["images"]["edge"]["tag"], "SITE_DOMAIN": cfg["domain"],
        "DATABASE_URL": url("sistec_runtime", "db_runtime"),
        "MIGRATION_DATABASE_URL": url("sistec_migrator", "db_migrator"),
        "DB_SSL_MODE": "verify-full", "PUBLIC_ORIGIN": "https://" + cfg["domain"],
        "SECRET_KEY": value["jwt"], "MFA_ENCRYPTION_KEY": value["mfa"], "REDIS_PASSWORD": value["redis"],
        "BOOTSTRAP_SUPERADMIN_EMAIL": cfg["superadmin_email"], "BOOTSTRAP_SUPERADMIN_PASSWORD": value["superadmin"],
        "SEED_DEMO_DATA": "false", "PHOTO_STORAGE_BACKEND": "s3", "S3_PHOTO_BUCKET": cfg["photo_bucket"],
        "S3_REGION": cfg["region"], "S3_PHOTO_PREFIX": "photographs",
        # Base Compose interpolation occurs before the AWS overlay removes these mounts.
        "TLS_CERTIFICATE_FILE": "/dev/null", "TLS_PRIVATE_KEY_FILE": "/dev/null",
        "SISTEC_METRICS_TOKEN": value["metrics"] if cfg["monitoring"] else "",
        "SISTEC_OBS_SECRET_DIR": "/etc/sistec/monitoring",
    }
    if any("\n" in str(item) or "'" in str(item) or "\r" in str(item) for item in environment.values()):
        raise ValueError("Unexpected environment characters")
    # Single-quoted dotenv values prevent Compose dollar interpolation.
    ENV.write_text("".join(f"{key}='{item}'\n" for key, item in environment.items()), encoding="utf-8")
    ENV.chmod(0o600)
    directory = Path(environment["SISTEC_OBS_SECRET_DIR"])
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    for filename, key in (("metrics_token", "metrics"), ("grafana_password", "grafana")):
        path = directory / filename
        path.write_text(value[key], encoding="ascii")
        path.chmod(0o644) # Parent is private; Docker binds files into nonroot observers.


def compose(directory: Path, *arguments: str):
    return run(["docker", "compose", "--env-file", str(ENV), "-p", "sistec-production",
                "-f", str(directory / "compose.production.yml"),
                "-f", str(directory / "compose.observability.yml"),
                "-f", str(directory / "infrastructure/deployment/compose.aws.yml"), *arguments])


def check_dns(cfg: dict) -> None:
    addresses = {item[4][0] for item in socket.getaddrinfo(cfg["domain"], 80, type=socket.SOCK_STREAM)}
    if cfg["public_ip"] not in addresses:
        raise RuntimeError("Point the application DNS A record to the Terraform application_ip first")


def check_https(cfg: dict) -> None:
    # The first ACME issuance is asynchronous. Verify the public trust chain;
    # never use --insecure, including when sslip.io is used.
    deadline = time.monotonic() + 300
    while True:
        try:
            run(["curl", "--fail", "--silent", "--show-error", "--max-time", "10", "--resolve",
                 cfg["domain"] + ":443:127.0.0.1", "https://" + cfg["domain"] + "/health/ready"])
            return
        except subprocess.CalledProcessError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(5)


def deploy(cfg: dict, commit: str, checksum: str) -> None:
    release = STATE / "releases" / (commit + "-" + checksum)
    release.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=STATE) as temporary:
        archive = Path(temporary) / "release.tar.gz"
        response = aws("s3", cfg).get_object(Bucket=cfg["artifact_bucket"], Key=f"releases/{commit}/{checksum}.tar.gz")
        try:
            with archive.open("wb") as stream:
                shutil.copyfileobj(response["Body"], stream)
        finally:
            response["Body"].close()
        # A failed attempt may have left an unactivated directory. Verify again in a fresh path.
        candidate = Path(temporary) / "verified"
        manifest = extract_verified(archive, candidate, checksum, commit)
        run(["docker", "load", "-i", str(candidate / "images.tar")])
        for image in manifest["images"].values():
            inspected = run(["docker", "image", "inspect", "--format", "{{.Id}}", image["tag"]], text=True).stdout.strip()
            if inspected != image["id"]:
                raise RuntimeError("Loaded image does not match the release manifest")
        (candidate / "images.tar").unlink()
        if release.exists():
            # Only our exact, verified, inactive release path may be replaced.
            if (STATE / "current").exists() and (STATE / "current").resolve() == release:
                pass # Revalidate and restart an already active release instead of skipping health checks.
            else:
                shutil.rmtree(release)
                shutil.move(str(candidate), release)
        else:
            shutil.move(str(candidate), release)
    value = runtime_secrets(cfg)
    prepare_roles(cfg, value)
    check_dns(cfg)
    activate_release(cfg, value, manifest, release, checksum)


def activate_release(cfg: dict, value: dict, manifest: dict, release: Path, checksum: str) -> None:
    commit = manifest["commit"]
    old = (STATE / "current").resolve() if (STATE / "current").exists() else None
    previous_env = ENV.read_text() if ENV.exists() else None
    previous_revision = revision(cfg, value)
    stopped = False
    try:
        if old:
            compose(old, "stop", "edge", "gateway", "backend")
            stopped = True
        backup(cfg, value, commit)
        write_environment(cfg, value, manifest)
        compose(release, "config", "--quiet")
        # Compose v2 run has no --no-build flag. The cloud overlay requires the
        # verified local image (pull_policy: never); run only builds with --build.
        compose(release, "--profile", "initialize", "run", "--rm", "--no-deps", "--pull", "never", "initialize")
        grant_runtime(cfg, value)
        compose(release, "up", "-d", "--no-build", "--wait", "redis")
        compose(release, "up", "-d", "--no-deps", "--no-build", "--wait", "--wait-timeout", "180", "--scale", "backend=2", "backend", "gateway")
        compose(release, "up", "-d", "--no-deps", "--no-build", "--wait", "edge")
        if cfg["monitoring"]:
            compose(release, "--profile", "monitoring", "up", "-d", "--no-build", "--wait", "prometheus", "grafana", "node-exporter")
        else:
            compose(release, "--profile", "monitoring", "stop", "prometheus", "grafana", "node-exporter")
        origin = "https://" + cfg["domain"]
        check_https(cfg)
        for path in ("/", "/health/ready"):
            run(["curl", "--fail", "--silent", "--show-error", "--max-time", "20", "--resolve",
                 cfg["domain"] + ":443:127.0.0.1", origin + path])
        status = run(["curl", "--silent", "--output", "/dev/null", "--write-out", "%{http_code}",
                      "--max-time", "10", "--resolve", cfg["domain"] + ":443:127.0.0.1", origin + "/api/auth/me"], text=True).stdout
        if status != "401":
            raise RuntimeError("Authentication availability check failed")
        active = compose(release, "ps", "--status", "running", "-q", "backend").stdout.splitlines()
        if len(active) != 2:
            raise RuntimeError("Expected two running backend replicas")
        pending = STATE / "current.pending"
        pending.unlink(missing_ok=True)
        pending.symlink_to(release, target_is_directory=True)
        pending.replace(STATE / "current")
        private_json(STATE / "last-deployment.json", {"commit": commit, "sha256": checksum,
            "revision": revision(cfg, value), "finished_at": datetime.now(timezone.utc).isoformat(), "status": "success"})
        print(json.dumps({"commit": commit, "status": "success", "replicas": 2, "monitoring": cfg["monitoring"]}))
    except Exception:
        # A schema change makes the previous image incompatible with exact-head validation.
        # Never downgrade or automatically restore a database backup.
        compose(release, "stop", "edge", "gateway", "backend")
        compatible = old and previous_env and revision(cfg, value) == previous_revision
        if compatible:
            ENV.write_text(previous_env, encoding="utf-8")
            ENV.chmod(0o600)
            compose(old, "up", "-d", "--no-build", "--no-deps", "--wait", "--scale", "backend=2", "backend", "gateway")
            compose(old, "up", "-d", "--no-build", "--no-deps", "--wait", "edge")
            print("Previous release restored; database revision was unchanged.", file=sys.stderr)
        elif stopped:
            print("Deployment stopped: schema compatibility requires operator review. No data was restored.", file=sys.stderr)
        raise


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit")
    parser.add_argument("--sha256")
    args = parser.parse_args()
    if not COMMIT.fullmatch(args.commit or "") or not DIGEST.fullmatch(args.sha256 or ""):
        parser.error("Use a full commit SHA and SHA-256 checksum")
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (STATE / "deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cfg = json.loads(CONFIG.read_text())
        deploy(cfg, args.commit, args.sha256)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Deployment failed ({type(error).__name__}); inspect the private host state. No secrets are printed.", file=sys.stderr)
        sys.exit(1)
