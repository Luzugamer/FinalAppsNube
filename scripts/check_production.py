"""Exercise the actual production images on a guarded, disposable local stack.

Run with Python 3: python scripts/check_production.py
No AWS credentials or production environment files are loaded. Reports and
temporary credentials stay outside the repository, under Nueva carpeta/tmp.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
from time import monotonic, sleep
import urllib.error
import urllib.request
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
PROJECT = "sistec-production-check"
MARKER = "com.sistec.production-check"


def free_port():
    excluded = []
    if os.name == "nt":
        result = subprocess.run(["netsh", "interface", "ipv4", "show", "excludedportrange", "protocol=tcp"],
            capture_output=True, text=True, errors="replace", check=True)
        excluded = [(int(a), int(b)) for a, b in re.findall(r"^\s*(\d+)\s+(\d+)\s*\*?\s*$", result.stdout, re.MULTILINE)]
    # Windows can offer an ephemeral socket that Docker Desktop cannot publish.
    for _ in range(500):
        port = 20000 + secrets.randbelow(20001)
        if any(start <= port <= end for start, end in excluded):
            continue
        with socket.socket() as listener:
            try:
                listener.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError("No free local port is available for the disposable check")


@contextmanager
def exclusive_lock(path):
    with path.open("a+b") as file:
        file.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Check:
    def __init__(self, root, backend_image=None, gateway_image=None, use_existing_images=False):
        self.use_existing_images = use_existing_images
        self.root = root
        self.run_id = uuid4().hex[:12]
        self.work = root / "production-check" / self.run_id
        self.output = root / "salida/production-check" / self.run_id
        self.work.mkdir(parents=True)
        self.output.mkdir(parents=True)
        self.tls = self.work / "tls"
        self.tls.mkdir()
        self.cert, self.key = self.tls / "fullchain.pem", self.tls / "privkey.pem"
        self.wrong_ca = self.tls / "untrusted.pem"
        self.cert.touch()
        self.key.touch()
        self.wrong_ca.touch()
        self.password = "Check-" + secrets.token_hex(16)
        self.http_port, self.https_port = free_port(), free_port()
        while self.http_port == self.https_port:
            self.https_port = free_port()
        self.origin = f"https://127.0.0.1:{self.https_port}"
        self.values = {
            "CHECK_DB_PASSWORD": secrets.token_hex(24), "PUBLIC_ORIGIN": self.origin,
            "PUBLIC_BIND_ADDRESS": "127.0.0.1", "HTTP_PORT": str(self.http_port), "HTTPS_PORT": str(self.https_port),
            "SECRET_KEY": secrets.token_hex(32), "MFA_ENCRYPTION_KEY": secrets.token_hex(32),
            "REDIS_PASSWORD": secrets.token_hex(24), "REDIS_NAMESPACE": "production-check",
            "TLS_CERTIFICATE_FILE": self.cert.as_posix(), "TLS_PRIVATE_KEY_FILE": self.key.as_posix(),
            "PRODUCTION_PROXY_PREFIX": "172.29.245", "SEED_DEMO_DATA": "false",
            "BOOTSTRAP_SUPERADMIN_EMAIL": "production-check@example.com", "BOOTSTRAP_SUPERADMIN_PASSWORD": self.password,
            "BACKEND_IMAGE": backend_image or "sistec-production-check-backend:local", "GATEWAY_IMAGE": gateway_image or "sistec-production-check-gateway:local",
            "MIGRATION_DATABASE_URL": "", "SISTEC_METRICS_TOKEN": "", "SISTEC_LOG_INGEST_URL": "", "SISTEC_LOG_INGEST_TOKEN": "",
            "DB_SSL_MODE": "verify-full", "DB_SSL_ROOT_CERT_FILE": "/run/postgres-test-ca/ca.pem",
            "CHECK_WRONG_CA_FILE": self.wrong_ca.as_posix(), "PHOTO_STORAGE_BACKEND": "local",
        }
        self.values["DATABASE_URL"] = f"postgresql://production_check:{self.values['CHECK_DB_PASSWORD']}@postgres-check:5432/sistec_production_check"
        self.environment = {**os.environ, **self.values, "COMPOSE_PROFILES": ""}
        self.env_file = self.work / "check.env"
        self.env_file.write_text("\n".join(key + "=" + json.dumps(value) for key, value in self.values.items()) + "\n")
        if os.name != "nt":
            self.work.chmod(0o700)
            self.env_file.chmod(0o600)
        self.base = ["docker", "compose", "--env-file", str(self.env_file), "-p", PROJECT,
            "-f", str(REPO / "compose.production.yml"), "-f", str(REPO / "compose.production-check.yml")]
        self.results = {}
        self.step = 0

    def command(self, args, *, data=None, allow_failure=False, timeout=180):
        self.step += 1
        result = subprocess.run(args, cwd=REPO, env=self.environment, input=data,
            text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)
        (self.output / f"step-{self.step:03}.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        if not allow_failure and result.returncode:
            raise RuntimeError(f"Step {self.step} failed; consult its report (exit {result.returncode})")
        return result

    def compose(self, *args, **kwargs):
        return self.command([*self.base, *args], **kwargs)

    def ids(self, service):
        return self.command(["docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}",
            "--filter", f"label=com.docker.compose.service={service}"]).stdout.splitlines()

    def inspect(self, identifier):
        # Inspect returns secrets; keep only the parsed result in memory, never in reports.
        result = subprocess.run(["docker", "inspect", identifier], env=self.environment, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
        return json.loads(result.stdout)[0]

    def assert_owned(self):
        containers = self.command(["docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}"]).stdout.splitlines()
        for identifier in containers:
            assert self.inspect(identifier)["Config"]["Labels"].get(MARKER) == "true", "Foreign container in check project"
        for kind in ("volume", "network"):
            identifiers = self.command(["docker", kind, "ls", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"]).stdout.splitlines()
            for identifier in identifiers:
                result = subprocess.run(["docker", kind, "inspect", identifier], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
                assert json.loads(result.stdout)[0].get("Labels", {}).get(MARKER) == "true", "Foreign resource in check project"

    def sql(self, statement):
        return self.compose("exec", "-T", "postgres-check", "psql", "-U", "production_check", "-d", "sistec_production_check", "-Atc", statement).stdout.strip()

    def snapshot(self):
        code = '''import json
from sqlalchemy import inspect,text
from app.db.session import engine
with engine.connect() as db:
 inspector=inspect(db)
 result={}
 for table in inspector.get_table_names():
  keys=inspector.get_pk_constraint(table)['constrained_columns']
  quoted=inspector.dialect.identifier_preparer.quote
  order=','.join(quoted(key) for key in keys)
  row=db.execute(text("SELECT count(*),md5(coalesce(jsonb_agg(to_jsonb(t) ORDER BY "+order+")::text,'[]')) FROM "+quoted(table)+" t")).one()
  result[table]=list(row)
 for sequence in inspector.get_sequence_names():
  result['sequence:'+sequence]=list(db.execute(text('SELECT last_value,is_called FROM '+inspector.dialect.identifier_preparer.quote(sequence))).one())
 print(json.dumps(result,sort_keys=True))
'''
        return json.loads(self.command(["docker", "exec", "-i", self.ids("backend")[0], "python", "-"], data=code).stdout)

    def request(self, method, path, body=None, token=None, expected=200, headers=None):
        request_headers = {"X-Request-ID": "prodcheck-" + uuid4().hex, **(headers or {})}
        if token:
            request_headers["Authorization"] = "Bearer " + token
        if isinstance(body, dict):
            request_headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode()
        request = urllib.request.Request(self.origin + path, data=body, headers=request_headers, method=method)
        try:
            response = self.opener.open(request, timeout=25)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            status, raw = response.status, response.read()
            assert status == expected, f"{method} {path.split('?')[0]}: expected {expected}, got {status}"
            content_type = response.headers.get("Content-Type", "")
            return json.loads(raw) if "application/json" in content_type else raw

    def certificates(self):
        script = '''from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from datetime import datetime,timedelta,timezone
from pathlib import Path
import ipaddress
key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'SisTec local production check')])
now=datetime.now(timezone.utc)
cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
 .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=1))
 .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost'),x509.DNSName('postgres-check'),x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),critical=False)
 .add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).sign(key,hashes.SHA256()))
Path('/certs/fullchain.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
Path('/certs/privkey.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
wrong_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
wrong_name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Untrusted test CA')])
wrong=(x509.CertificateBuilder().subject_name(wrong_name).issuer_name(wrong_name).public_key(wrong_key.public_key())
 .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=1))
 .add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True).sign(wrong_key,hashes.SHA256()))
Path('/certs/untrusted.pem').write_bytes(wrong.public_bytes(serialization.Encoding.PEM))
'''
        user = f"{os.getuid()}:{os.getgid()}" if os.name != "nt" else "10001:10001"
        self.command(["docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--user", user, "--mount", f"type=bind,source={self.tls},target=/certs",
            self.values["BACKEND_IMAGE"], "python", "-"], data=script)
        if os.name != "nt":
            self.cert.chmod(0o644)
            self.wrong_ca.chmod(0o644)
            self.key.chmod(0o644)  # Private parent; mounted as a single read-only file for UID 101.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(self.cert))))

    def verify_database_tls(self):
        probe = '''import json
from sqlalchemy import create_engine,text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool
from app.core.config import settings
from app.db.connection import database_connect_args
def connect(url):
    return create_engine(url,poolclass=NullPool,connect_args=database_connect_args(url))
target=settings.DATABASE_URL
engine=connect(target)
with engine.connect() as connection:
    assert connection.execute(text("SELECT current_setting('sistec.environment')")).scalar() == 'test'
    assert connection.execute(text('SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()')).scalar() is True
engine.dispose()
for scenario in ('hostname','authority'):
    url=target
    if scenario == 'hostname':
        url=make_url(target).set(host='postgres-wrong-name').render_as_string(hide_password=False)
    else:
        settings.DB_SSL_ROOT_CERT_FILE='/run/postgres-test-ca/untrusted.pem'
    engine=connect(url)
    try:
        with engine.connect(): pass
    except OperationalError as error:
        message=str(error).lower()
        assert 'certificate verify failed' in message or 'does not match host name' in message
    else:
        raise AssertionError('TLS accepted an invalid certificate or hostname')
    finally:
        engine.dispose()
print(json.dumps({'verified_tls':True,'wrong_hostname_rejected':True,'untrusted_ca_rejected':True}))
'''
        result = self.compose("run", "--rm", "--no-deps", "--entrypoint", "python", "backend", "-c", probe)
        self.results.update(json.loads(result.stdout.strip().splitlines()[-1]))

    def run(self):
        endpoint = self.command(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"] ).stdout.strip()
        assert endpoint.startswith(("npipe://", "unix://"))
        assert not os.environ.get("DOCKER_HOST") or os.environ["DOCKER_HOST"].startswith(("npipe://", "unix://"))
        self.assert_owned()
        self.compose("config", "--quiet")
        self.compose("--profile", "*", "down", "--volumes", "--remove-orphans")
        if not self.use_existing_images:
            print("Building production images", flush=True)
            self.compose("build", "backend", "gateway", timeout=1200)
        else:
            for image in (self.values["BACKEND_IMAGE"], self.values["GATEWAY_IMAGE"]):
                self.command(["docker", "image", "inspect", "--format", "{{.Id}}", image])
        self.certificates()
        try:
            self.compose("up", "-d", "--wait", "postgres-check", "redis")
            # RDS does not grant the PostgreSQL SUPERUSER privilege. Exercise the
            # migrations and application as the ordinary owner of this test DB.
            # Bootstrap SQL goes through stdin, so the random test password does
            # not appear in command arguments or captured stdout/stderr.
            bootstrap = ("CREATE ROLE production_check LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD '"
                + self.values["CHECK_DB_PASSWORD"] + "'; ALTER DATABASE sistec_production_check OWNER TO production_check;")
            self.compose("exec", "-T", "postgres-check", "psql", "-v", "ON_ERROR_STOP=1", "-U", "fixture_admin",
                "-d", "sistec_production_check", data=bootstrap)
            assert self.sql("SELECT current_database()||':'||current_setting('sistec.environment')") == "sistec_production_check:test"
            assert self.sql("SELECT NOT rolsuper FROM pg_roles WHERE rolname=current_user") == "t"
            self.results["initialization_without_postgresql_superuser"] = True
            print("Checking that replicas refuse an empty schema", flush=True)
            result = self.compose("run", "--rm", "--no-deps", "backend", allow_failure=True)
            assert result.returncode != 0
            assert self.sql("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'") == "0"
            self.results["serving_does_not_initialize_empty_database"] = True
            self.compose("--profile", "initialize", "run", "--rm", "--no-deps", "initialize")
            assert self.sql("SELECT count(*) FROM users") == "1"
            self.results["explicit_initialization_only_one_bootstrap_account"] = True
            self.compose("up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "--scale", "backend=2", "backend", "gateway")
            self.verify_database_tls()
            self.exercise()
            before = self.snapshot()
            self.compose("--profile", "initialize", "run", "--rm", "--no-deps", "initialize")
            assert self.snapshot() == before
            self.results["second_initialization_preserves_rows_and_sequences"] = True
            self.compose("restart", "backend", "gateway")
            self.compose("up", "-d", "--no-deps", "--wait", "--wait-timeout", "120", "--scale", "backend=2", "backend", "gateway")
            assert self.snapshot() == before
            assert self.request("GET", "/health/ready") == {"status": "ready"}
            assert self.request("GET", self.photo_url) == self.photo_bytes
            assert self.request("GET", "/api/auth/mfa/status", token=self.mfa_token)["enabled"]
            self.results["restart_preserves_rows_sequences_and_accounts"] = True
            self.results["photographs_and_mfa_survive_backend_restart"] = True
        finally:
            self.assert_owned()
            self.compose("--profile", "*", "down", "--volumes", "--remove-orphans")
        report = {"passed": True, "checks": self.results, "aws_modified": False, "project": PROJECT}
        (self.output / "result.json").write_text(json.dumps(report, indent=2))
        print(json.dumps(report), flush=True)
        print("Reports: " + str(self.output), flush=True)

    def exercise(self):
        print("Checking HTTPS, business flows and isolation", flush=True)
        html = self.request("GET", "/")
        assert b"/@vite/client" not in html and b"/assets/" in html
        assert self.request("GET", "/servicios/123") == html
        asset = re.search(rb'src="(/assets/[^\"]+\.js)"', html).group(1).decode()
        self.request("GET", asset)
        self.request("GET", "/metrics", expected=404)
        self.request("GET", "/api/unknown", expected=404)
        self.results["static_react_spa_and_private_metrics"] = True
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args): return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        try:
            opener.open(f"http://127.0.0.1:{self.http_port}/servicios")
        except urllib.error.HTTPError as error:
            assert error.code == 308 and error.headers["Location"] == self.origin + "/servicios"
        else:
            raise AssertionError("HTTP must redirect to HTTPS")
        self.results["https_redirect_and_certificate_verification"] = True
        root = self.request("POST", "/api/auth/login", {"email": self.values["BOOTSTRAP_SUPERADMIN_EMAIL"], "password": self.password})["access_token"]
        actors = {}
        for label in ("A", "B"):
            email = f"production-check-{label.lower()}@example.com"
            self.request("POST", "/api/companies/", {"nombre": "Production check " + label,
                "admin_nombre": "Administrador", "admin_email": email, "admin_password": self.password}, token=root, expected=201)
            actors[label] = self.request("POST", "/api/auth/login", {"email": email, "password": self.password})["access_token"]
        token = actors["A"]
        assert self.request("GET", "/api/auth/mfa/status", token=token, headers={"X-Forwarded-Proto": "http"})["available"]
        for _ in range(24): self.request("GET", "/api/auth/me", token=token)
        logs = self.compose("logs", "--no-color", "gateway").stdout
        upstreams = set(re.findall(r'"upstream":"([^",]+:8000)"', logs))
        assert len(upstreams) == 2
        self.results["two_replicas_receive_requests_and_trust_only_tls_proxy"] = True
        customer = self.request("POST", "/api/clients/", {"nombres": "Cliente", "apellidos": "Prueba", "documento": "CHECK-A", "telefono": "999000001"}, token=token, expected=201)
        service = self.request("POST", "/api/services/", {"cliente_id": customer["id"], "tipo_servicio": "ReparaciÃ³n", "descripcion": "Prueba de producciÃ³n", "monto": 100}, token=token, expected=201)
        service_id = service["id"]
        self.request("GET", f"/api/services/{service_id}", token=actors["B"], expected=404)
        def pay(_):
            try:
                self.request("POST", "/api/payments/", {"servicio_id": service_id, "monto": 80, "metodo_pago": "EFECTIVO"}, token=token, expected=201)
                return 201
            except AssertionError as error:
                assert "got 400" in str(error)
                return 400
        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(pay, range(2))) == [201, 400]
        summary = self.request("GET", f"/api/payments/service/{service_id}", token=token)
        assert summary["resumen"]["total_pagado"] == 80
        invoice = self.request("POST", "/api/invoices/", {"servicio_id": service_id, "tipo_comprobante": "BOLETA", "serie": "B001"}, token=token, expected=201)
        assert self.request("GET", f"/api/invoices/{invoice['id']}/pdf", token=token).startswith(b"%PDF")
        self.request("GET", f"/api/invoices/{invoice['id']}/pdf", token=actors["B"], expected=404)
        self.results["tenant_isolation_concurrent_payments_and_pdf"] = True
        session = self.request("POST", "/api/uploads/session/create", token=token)
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=")
        boundary = "Check" + uuid4().hex
        multipart = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="photo.png"\r\nContent-Type: image/png\r\n\r\n'.encode() + png + f"\r\n--{boundary}--\r\n".encode())
        path = f"/api/uploads/session/{session['session_id']}/upload"
        self.request("POST", path, multipart, headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
        self.request("POST", path, multipart, headers={"Content-Type": "multipart/form-data; boundary=" + boundary}, expected=409)
        photo = self.request("GET", f"/api/uploads/session/{session['session_id']}", token=token)["photo_url"]
        self.photo_url, self.photo_bytes = photo, png
        for _ in range(4): assert self.request("GET", photo) == png
        self.results["shared_qr_sessions_and_public_photographs"] = True
        request = urllib.request.Request(self.origin + "/api/events/stream", headers={"Authorization": "Bearer " + token})
        with self.opener.open(request, timeout=10) as stream:
            assert stream.headers["Content-Type"].startswith("text/event-stream")
            ready = b"".join(stream.readline() for _ in range(3))
            assert b"ready" in ready and b"resync" in ready
        self.results["sse_ready_without_buffering"] = True
        enrollment = self.request("POST", "/api/auth/mfa/enrollment/start", {"password": self.password}, token=token)
        code = self.command(["docker", "exec", "-i", self.ids("backend")[0], "python", "-c",
            "import sys,pyotp; print(pyotp.TOTP(sys.stdin.read()).now())"], data=enrollment["secret"]).stdout.strip()
        factor = self.request("POST", "/api/auth/mfa/enrollment/confirm",
            {"enrollment_id": enrollment["enrollment_id"], "code": code}, token=token)
        challenge = self.request("POST", "/api/auth/login", {"email": "production-check-a@example.com", "password": self.password})
        verified = self.request("POST", "/api/auth/mfa/verify-login", {"challenge_id": challenge["challenge_id"],
            "code": factor["recovery_codes"][0], "use_recovery": True})
        assert verified["mfa_verified"]
        self.mfa_token = verified["access_token"]
        self.results["mfa_enrollment_and_verified_login_over_https"] = True
        for service_name in ("backend", "gateway", "redis"):
            for identifier in self.ids(service_name):
                details = self.inspect(identifier)
                assert details["HostConfig"]["ReadonlyRootfs"] and details["Config"]["User"] not in ("", "0", "root")
                if service_name != "gateway": assert not details["HostConfig"].get("PortBindings")
                if service_name == "backend":
                    environment = dict(item.split("=", 1) for item in details["Config"]["Env"])
                    assert environment["DB_STARTUP_MODE"] == "verify" and "BOOTSTRAP_SUPERADMIN_PASSWORD" not in environment
                    # Only public test CA files may be mounted; application code
                    # and runtime dependencies must come from the built image.
                    for mount in details["Mounts"]:
                        if mount["Type"] == "bind":
                            assert mount["Destination"] in ("/run/postgres-test-ca/ca.pem", "/run/postgres-test-ca/untrusted.pem")
                            assert not mount["RW"]
        self.results["nonroot_readonly_private_backends_without_source_mounts"] = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-root", type=Path, default=REPO.parent / "Nueva carpeta/tmp")
    parser.add_argument("--backend-image")
    parser.add_argument("--gateway-image")
    parser.add_argument("--use-existing-images", action="store_true")
    args = parser.parse_args()
    root = args.work_root.resolve()
    if root == REPO or root.is_relative_to(REPO):
        raise RuntimeError("Reports and credentials must stay outside the repository")
    root.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(root / "production-check.lock"):
        Check(root, args.backend_image, args.gateway_image, args.use_existing_images).run()


if __name__ == "__main__":
    main()
