"""Disposable Caddy + actual compiled Nginx gateway smoke test. No AWS or public ACME."""
import argparse
import json
import os
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


def command(*args):
    return subprocess.check_output(["docker", *args], text=True, stderr=subprocess.PIPE).strip()


def port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def check(work: Path, gateway: str, edge: str) -> None:
    work = work.resolve()
    if work == ROOT or work.is_relative_to(ROOT):
        raise ValueError("Keep test output outside the repository")
    work.mkdir(parents=True, exist_ok=True)
    label = "sistec-cloud-check-" + uuid4().hex[:10]
    containers = []
    network = None
    http, https = port(), port()
    while https == http:
        https = port()
    config = (ROOT / "infrastructure/deployment/Caddyfile").read_text().replace(
        "admin off", "admin off\n\tskip_install_trust").replace("{$SITE_DOMAIN}", "localhost").replace(
        "reverse_proxy", "tls internal\n\treverse_proxy", 1)
    caddyfile = work / "Caddyfile"
    caddyfile.write_text(config)
    caddyfile.chmod(0o644)
    checks = {}
    overlay = json.loads(command("compose", "-f", str(ROOT / "infrastructure/deployment/compose.aws.yml"),
                                 "config", "--no-consistency", "--no-interpolate", "--format", "json"))
    edge_tmpfs = overlay["services"]["edge"]["tmpfs"]
    if len(edge_tmpfs) != 1 or not edge_tmpfs[0].startswith("/tmp:"):
        raise RuntimeError("The actual cloud overlay must declare one absolute edge tmpfs mount")
    fixture = '''import http.server,json,socket
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  data=json.dumps({'replica':socket.gethostname(),'proto':self.headers.get('X-Forwarded-Proto'),'request_id':self.headers.get('X-Request-ID')}).encode()
  self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
 def do_POST(self): self.do_GET()
http.server.ThreadingHTTPServer(('0.0.0.0',8000),Handler).serve_forever()
'''
    def start(name, *arguments):
        containers.append(label + "-" + name)
        identifier = command("run", "-d", "--name", label + "-" + name, "--label", "com.sistec.cloud-check=" + label,
                             "--network", network, *arguments)
        return identifier
    try:
        endpoint = command("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
        if not endpoint.startswith(("npipe://", "unix://")):
            raise RuntimeError("This check only manages a local Docker engine")
        network = command("network", "create", "--subnet", "172.29.246.0/24", "--label", "com.sistec.cloud-check=" + label, label)
        for index in range(2):
            start("backend-" + str(index), "--network-alias", "backend", "--ip", "172.29.246." + str(100 + index), "--read-only", "--cap-drop", "ALL",
                  "python:3.12-slim", "python", "-u", "-c", fixture)
        start("gateway", "--network-alias", "gateway", "--ip", "172.29.246.2", "--read-only", "--cap-drop", "ALL",
              "--tmpfs", "/tmp:uid=101,gid=101,mode=0700", "--tmpfs", "/etc/nginx/conf.d:uid=101,gid=101,mode=0700",
              "-e", "PUBLIC_ORIGIN=https://localhost", "-e", "PRODUCTION_PROXY_PREFIX=172.29.246",
              "-e", "NGINX_ENVSUBST_FILTER=PUBLIC_ORIGIN|PRODUCTION_PROXY_PREFIX",
              "-e", "NGINX_ENVSUBST_TEMPLATE_DIR=/etc/nginx/cloud-templates", gateway)
        edge_id = start("edge", "--ip", "172.29.246.3", "--read-only", "--cap-drop", "ALL", "--tmpfs", edge_tmpfs[0],
                        "--mount", "type=volume,target=/data", "--mount", "type=volume,target=/config",
                        "--mount", f"type=bind,source={caddyfile},target=/etc/caddy/Caddyfile,readonly",
                        "-p", f"127.0.0.1:{http}:8080", "-p", f"127.0.0.1:{https}:8443", edge)
        certificate = work / "local-test-ca.pem"
        for attempt in range(60):
            try:
                command("cp", edge_id + ":/data/caddy/pki/authorities/local/root.crt", str(certificate))
                break
            except subprocess.CalledProcessError:
                if attempt == 59:
                    raise
                time.sleep(1)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(
            context=ssl.create_default_context(cafile=str(certificate))))
        origin = f"https://localhost:{https}"
        for attempt in range(60):
            try:
                with opener.open(origin + "/", timeout=5) as response:
                    html = response.read()
                assert b"/assets/" in html and b"/@vite/client" not in html
                break
            except (OSError, AssertionError):
                if attempt == 59:
                    raise
                time.sleep(1)
        checks["verified_https_and_compiled_react"] = True
        replicas = set()
        for index in range(12):
            request = urllib.request.Request(origin + "/api/probe", headers={"X-Request-ID": "cloud-check-123456"},
                                             data=b"{}" if index % 2 else None)
            with opener.open(request, timeout=5) as response:
                result = json.load(response)
                assert result["proto"] == "https" and result["request_id"] == "cloud-check-123456"
                replicas.add(result["replica"])
        assert len(replicas) == 2
        checks["two_replicas_reads_writes_https_context_and_request_id"] = True
        try:
            opener.open(origin + "/metrics", timeout=5)
            raise AssertionError("Public metrics must be denied")
        except urllib.error.HTTPError as error:
            assert error.code == 404
        checks["metrics_private"] = True
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args): return None
        plain = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        try:
            plain.open(f"http://localhost:{http}/services", timeout=5)
            raise AssertionError("HTTP must redirect")
        except urllib.error.HTTPError as error:
            assert error.code == 308 and error.headers["Location"].startswith("https://localhost/")
        checks["automatic_http_to_https_redirect"] = True
        command("restart", edge_id)
        for attempt in range(30):
            try:
                with opener.open(origin + "/", timeout=5) as response:
                    assert response.status == 200
                break
            except OSError:
                if attempt == 29:
                    raise
                time.sleep(1)
        checks["certificate_survives_edge_restart"] = True
        for identifier in containers[-2:]:
            inspection = json.loads(command("inspect", identifier))[0]
            assert inspection["HostConfig"]["ReadonlyRootfs"] and inspection["Config"]["User"] not in {"", "root", "0"}
        checks["nonroot_readonly_edge_and_gateway"] = True
        (work / "result.json").write_text(json.dumps({"passed": True, "checks": checks}, indent=2))
        print(json.dumps(checks))
    except Exception:
        for identifier in containers:
            try:
                (work / (identifier + ".log")).write_text(command("logs", identifier))
            except subprocess.CalledProcessError:
                pass
        raise
    finally:
        for identifier in reversed(containers):
            try:
                command("rm", "-fv", identifier)
            except subprocess.CalledProcessError:
                pass
        if network:
            command("network", "rm", network)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-root", type=Path, required=True)
    parser.add_argument("--gateway", required=True)
    parser.add_argument("--edge", required=True)
    args = parser.parse_args()
    check(args.work_root, args.gateway, args.edge)
