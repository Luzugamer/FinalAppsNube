from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from threading import Event, Thread
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from app.core.config import settings
from app.main import app
from app.observability.logging import JsonHandler, LogShipper, SafeJsonFormatter
from app.observability.metrics import exposition
from testing.baseline import evidence
from testing.installation import live_api

pytestmark = [pytest.mark.integration, pytest.mark.observability]


@pytest.fixture
def events(baseline_environment):
    result = []
    class Capture(logging.Handler):
        def emit(self, record):
            result.append(json.loads(SafeJsonFormatter().format(record)))
    handler = Capture()
    logger = logging.getLogger("sistec")
    logger.addHandler(handler)
    yield result
    logger.removeHandler(handler)


def test_request_id_and_authenticated_identity_reach_json_logs(business_case, events):
    case = business_case
    identifier = uuid4().hex
    response = case.client.get(f"/api/services/{case.records['A']['orders']['payment']['id']}",
        headers={**case.actor("A").headers, "X-Request-ID": identifier})
    assert response.status_code == 200 and response.headers["x-request-id"] == identifier
    own = [r for r in events if r["request_id"] == identifier]
    assert [r["event"] for r in own] == ["request_started", "http_request"]
    assert own[-1]["usuario_id"] == case.actor("A").id
    assert own[-1]["empresa_id"] == case.environment.tenants["A"].id
    assert own[-1]["route"] == "/api/services/{service_id}"
    evidence("observability-request", {"request_id": identifier, "events": own})


def test_concurrent_tenants_never_share_logging_context(business_case, events):
    case = business_case
    ids = {label: uuid4().hex for label in ("A", "B")}
    def request(label):
        return case.client.get("/api/dashboard/stats", headers={**case.actor(label).headers, "X-Request-ID": ids[label]})
    with ThreadPoolExecutor(2) as pool:
        assert all(r.status_code == 200 for r in pool.map(request, ("A", "B")))
    for label in ("A", "B"):
        final = next(r for r in events if r["request_id"] == ids[label] and r["event"] == "http_request")
        assert final["empresa_id"] == case.environment.tenants[label].id
        assert final["usuario_id"] == case.actor(label).id


def test_cross_company_rejection_keeps_validated_actor_not_supplied_headers(business_case, events):
    case = business_case
    identifier = uuid4().hex
    other = case.environment.tenants["B"].id
    response = case.client.get(f"/api/dashboard/stats?empresa_id={other}", headers={
        **case.actor("A").headers, "X-Request-ID": identifier, "X-Empresa-ID": str(other)})
    assert response.status_code == 403
    final = next(r for r in events if r["request_id"] == identifier and r["event"] == "http_request")
    assert final["empresa_id"] == case.environment.tenants["A"].id


def test_metrics_are_operator_only_and_have_no_tenant_identifiers(business_case):
    case = business_case
    assert case.client.get("/metrics").status_code == 401
    assert case.client.get("/metrics", headers=case.actor("A").headers).status_code == 401
    assert case.client.get("/metrics", headers=case.environment.superadmin.headers).status_code == 401
    response = case.client.get("/metrics", headers={"Authorization": "Bearer " + settings.METRICS_TOKEN.get_secret_value()})
    assert response.status_code == 200
    assert "sistec_http_request_duration_seconds_bucket" in response.text
    assert "sistec_db_query_duration_seconds_bucket" in response.text
    assert all(label not in response.text for label in ('request_id=', 'usuario_id=', 'empresa_id='))


def sample(raw, route):
    return sum(s.value for family in text_string_to_metric_families(raw) for s in family.samples
        if s.name == "sistec_http_requests_total" and s.labels == {"method": "GET", "route": route, "status": "200"})


def test_metrics_aggregate_two_independent_backend_processes(business_case):
    case = business_case
    route = "/api/services/{service_id}"
    before = sample(exposition().decode(), route)
    with live_api("metrics-worker-1", suite="integration") as first, live_api("metrics-worker-2", suite="integration") as second:
        assert first.test_process_pid != second.test_process_pid
        path = f"/api/services/{case.records['A']['orders']['payment']['id']}"
        for client in (first, second):
            assert client.get(path, headers=case.actor("A").headers).status_code == 200
        raw = first.get("/metrics", headers={"Authorization": "Bearer " + settings.METRICS_TOKEN.get_secret_value()}).text
        assert sample(raw, route) == before + 2
        evidence("observability-multiprocess", {"processes": [first.test_process_pid, second.test_process_pid],
            "before": before, "after": sample(raw, route), "route": route})


def test_unhandled_failure_keeps_request_id_and_transaction_rollback(business_case, events):
    from app.models.audit import Audit
    from test_transaction_atomicity import fail_insert, snapshot
    case = business_case
    identifier = uuid4().hex
    before = snapshot()
    with fail_insert(Audit):
        client = TestClient(app, raise_server_exceptions=False)
        response = client.post("/api/payments/", headers={**case.actor("A").headers, "X-Request-ID": identifier},
            json={"servicio_id": case.records["A"]["orders"]["payment"]["id"], "monto": 40, "metodo_pago": "EFECTIVO"})
    assert response.status_code == 500 and response.headers["x-request-id"] == identifier
    assert response.json() == {"detail": "Error interno del servidor"}
    assert snapshot() == before
    final = next(r for r in events if r["request_id"] == identifier and r["event"] == "http_request")
    assert final["http_status"] == 500 and final["error_type"] == "InjectedFailure"


def test_shipper_delivers_json_without_blocking_request_thread():
    received = []
    arrived = Event()
    class Sink(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            arrived.set()
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Sink)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    shipper = LogShipper(f"http://127.0.0.1:{server.server_port}", "test-token")
    try:
        shipper.submit(json.dumps({"request_id": "integration-delivery", "event": "http_request"}))
        assert arrived.wait(3) and received == [{"request_id": "integration-delivery", "event": "http_request"}]
    finally:
        shipper.close()
        server.shutdown()
        server.server_close()


def test_unavailable_logstash_never_prevents_business_commit(business_case):
    from app.observability.metrics import LOG_DROPS
    case = business_case
    shipper = LogShipper("http://127.0.0.1:1", "test-token", capacity=4, timeout=.1)
    handler = JsonHandler(shipper)
    logger = logging.getLogger("sistec")
    before = LOG_DROPS.labels("sink_unavailable")._value.get()
    logger.addHandler(handler)
    try:
        started = monotonic()
        response = case.client.post("/api/payments/", headers=case.actor("A").headers,
            json={"servicio_id": case.records["A"]["orders"]["payment"]["id"], "monto": 40, "metodo_pago": "EFECTIVO"})
        assert response.status_code == 201 and monotonic() - started < 3
        deadline = monotonic() + 2
        while LOG_DROPS.labels("sink_unavailable")._value.get() == before and monotonic() < deadline:
            sleep(.02)
        assert LOG_DROPS.labels("sink_unavailable")._value.get() > before
    finally:
        logger.removeHandler(handler)
        shipper.close()


def test_database_metrics_failure_does_not_prevent_payment(business_case, monkeypatch):
    from unittest.mock import Mock
    from app.observability.database import DB_DURATION
    case = business_case
    monkeypatch.setattr(DB_DURATION, "labels", Mock(side_effect=OSError("telemetry failure")))
    response = case.client.post("/api/payments/", headers=case.actor("A").headers, json={
        "servicio_id": case.records["A"]["orders"]["payment"]["id"], "monto": 40, "metodo_pago": "EFECTIVO"})
    assert response.status_code == 201


@pytest.mark.parametrize("monitoring,elk", [(False, False), (True, False), (False, True), (True, True)])
def test_cold_start_business_and_audit_do_not_require_observers(business_case, monitoring, elk):
    """Real API processes must work without Prometheus, Grafana or a reachable ELK."""
    from pathlib import Path
    import os
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.audit import Audit
    case = business_case
    label = f"profiles-{int(monitoring)}-{int(elk)}"
    identifier = uuid4().hex
    with live_api(label, suite="integration", overrides={
        "METRICS_TOKEN": "profile-test-token" if monitoring else "",
        "LOG_INGEST_URL": "http://127.0.0.1:1" if elk else "",
        "LOG_INGEST_TOKEN": "profile-test-token" if elk else "",
        "LOG_INGEST_TIMEOUT_SECONDS": "0.1",
    }) as client:
        response = client.post("/api/payments/", headers={**case.actor("A").headers, "X-Request-ID": identifier},
            json={"servicio_id": case.records["A"]["orders"]["payment"]["id"], "monto": 40, "metodo_pago": "EFECTIVO"})
        assert response.status_code == 201
        assert response.headers["X-Request-ID"] == identifier
        payment_id = response.json()["id"]
        assert client.get(f"/api/services/{case.records['B']['orders']['payment']['id']}", headers=case.actor("A").headers).status_code == 404
        metrics = client.get("/metrics", headers={"Authorization": "Bearer profile-test-token"})
        assert metrics.status_code == (200 if monitoring else 503)
        with SessionLocal() as db:
            audit = db.scalar(select(Audit).where(Audit.entidad == "Payment", Audit.entidad_id == payment_id))
            assert audit and audit.empresa_id == case.environment.tenants["A"].id
    logs = (Path(os.environ["TEST_REPORT_DIR"]) / "acceptance" / (label + "-server.log")).read_text()
    records = [json.loads(line) for line in logs.splitlines() if line.startswith('{')]
    assert any(row.get("request_id") == identifier and row.get("http_status") == 201 for row in records)
    assert "profile-test-token" not in logs
    evidence(label, {"payment_and_audit_committed": True, "stdout_json": True,
        "monitoring_configured": monitoring, "elk_configured_but_unreachable": elk})
