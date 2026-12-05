"""Read-only local stack verification plus one unauthenticated API request."""
import argparse
import base64
import json
from pathlib import Path
from time import monotonic, sleep
import urllib.error
import urllib.parse
import urllib.request
from uuid import uuid4


def check(settings_file: Path, output: Path, *, verify_previous=False, profile="all"):
    monitoring = profile in ("monitoring", "all")
    elk = profile in ("elk", "all")
    previous_file = output / ("observability-stack.json" if profile == "all" else f"observability-{profile}.json")
    previous = json.loads(previous_file.read_text(encoding="utf-8")) if verify_previous and previous_file.exists() else None
    config = json.loads(settings_file.read_text(encoding="utf-8-sig"))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def api(port, path, *, credentials=None, body=None):
        headers = {"kbn-xsrf": "sistec-check"}
        if credentials:
            headers["Authorization"] = "Basic " + base64.b64encode((credentials[0] + ":" + credentials[1]).encode()).decode()
        if body is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"http://127.0.0.1:{port}" + path,
            data=json.dumps(body).encode() if body is not None else None, headers=headers)
        with opener.open(req, timeout=15) as response:
            return json.load(response)
    prometheus = config["PrometheusPort"]
    grafana = config["GrafanaPort"]
    kibana = config["KibanaPort"]
    grafana_auth = ("sistec", config["GrafanaPassword"]) if monitoring else None
    kibana_auth = ("sistec_observer", config["ObserverPassword"]) if elk else None
    assert api(config["ApiPort"], "/health/ready") == {"status": "ready"}
    if monitoring:
        targets = api(prometheus, "/api/v1/targets")["data"]["activeTargets"]
        assert {t["labels"]["job"] for t in targets if t["health"] == "up"} >= {"sistec-api", "sistec-vm", "prometheus"}
        replicas = [t for t in targets if t["labels"]["job"] == "sistec-api"]
        assert len(replicas) == config.get("BackendReplicas", 2) and all(t["health"] == "up" for t in replicas)
        dashboard_results = []
        for uid in ("sistec-api", "sistec-vm"):
            dashboard = api(grafana, "/api/dashboards/uid/" + uid, credentials=grafana_auth)
            assert dashboard["meta"]["provisioned"]
            panels = dashboard["dashboard"]["panels"]
            for panel in panels:
                for target in panel.get("targets", []):
                    query = api(prometheus, "/api/v1/query?" + urllib.parse.urlencode({"query": target["expr"]}))
                    assert query["status"] == "success", panel["title"]
            dashboard_results.append({"uid": uid, "panels": len(panels), "queries_valid": True})
        memory = api(prometheus, "/api/v1/query?query=node_memory_MemTotal_bytes")["data"]["result"]
        assert memory and float(memory[0]["value"][1]) > 0
        cpu = api(prometheus, "/api/v1/query?query=node_cpu_seconds_total")["data"]["result"]
        disk = api(prometheus, "/api/v1/query?query=node_filesystem_size_bytes")["data"]["result"]
        assert cpu and disk and any(float(row["value"][1]) > 0 for row in disk)
    if elk:
        view = api(kibana, "/api/data_views/data_view/sistec-logs", credentials=kibana_auth)
        assert view["data_view"]["title"] == "sistec-logs-*"
        search = api(kibana, "/api/saved_objects/search/sistec-requests", credentials=kibana_auth)
        assert "app.request_id" in search["attributes"]["columns"]
    identifier = "obs-check-" + uuid4().hex
    canary = "private-canary-" + uuid4().hex
    request = urllib.request.Request(f"http://127.0.0.1:{config['ApiPort']}/api/clients/?password=" + canary,
        headers={"X-Request-ID": identifier, "Authorization": "Bearer " + canary})
    try:
        opener.open(request, timeout=10)
        raise AssertionError("The unauthenticated request must be rejected")
    except urllib.error.HTTPError as response:
        assert response.code == 401 and response.headers["X-Request-ID"] == identifier
    if elk:
        path = "/api/console/proxy?" + urllib.parse.urlencode({"path": "sistec-logs-*/_search", "method": "POST"})
        deadline = monotonic() + 40
        while monotonic() < deadline:
            try:
                result = api(kibana, path, credentials=kibana_auth, body={"size": 10,
                    "query": {"term": {"app.request_id": identifier}}})
                logs = [row["_source"] for row in result["hits"]["hits"]]
                if {row["app"]["event"] for row in logs} >= {"request_started", "http_request"}:
                    break
            except urllib.error.HTTPError as error:
                if error.code not in (404, 503):
                    raise
            sleep(.5)
        else:
            raise AssertionError("The request did not arrive in Elasticsearch through Logstash")
        assert canary not in json.dumps(logs)
        final = next(row["app"] for row in logs if row["app"]["event"] == "http_request")
        assert final["http_status"] == 401 and final["route"] == "/api/clients/"
        previous_preserved = None
        if previous:
            prior = api(kibana, path, credentials=kibana_auth, body={"size": 0,
                "query": {"term": {"app.request_id": previous["request_id"]}}})
            assert prior["hits"]["total"]["value"] >= 2
            previous_preserved = True
    report = {"passed": True, "profile": profile, "request_id": identifier, "http_status": 401,
        "application_ready": True, "monitoring_checked": monitoring, "elk_checked": elk}
    if monitoring:
        report.update({"targets": [{"job": t["labels"]["job"], "health": t["health"]} for t in targets],
            "dashboards": dashboard_results, "linux_vm_memory_bytes": int(float(memory[0]["value"][1])),
            "cpu_samples_present": True, "disk_samples_present": True})
    if elk:
        report.update({"kibana_data_view": "sistec-logs-*", "request_reached_elasticsearch": True,
            "sensitive_canary_absent": True, "logs": logs, "previous_request_preserved": previous_preserved})
    output.mkdir(parents=True, exist_ok=True)
    previous_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "logs"}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--settings", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verify-previous", action="store_true")
    parser.add_argument("--profile", choices=("app", "monitoring", "elk", "all"), default="all")
    args = parser.parse_args()
    repository = Path(__file__).resolve().parents[2]
    if args.output.resolve().is_relative_to(repository):
        raise RuntimeError("El informe debe guardarse fuera del proyecto")
    check(args.settings, args.output, verify_previous=args.verify_previous, profile=args.profile)
