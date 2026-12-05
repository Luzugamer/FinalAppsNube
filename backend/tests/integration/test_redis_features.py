"""Real Redis, PostgreSQL and two independent HTTP server processes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep
import json

import pytest
from redis.exceptions import ConnectionError, TimeoutError
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.redis_client import get_redis, namespace
from app.db.session import SessionLocal
from app.main import app
from app.services import dashboard_cache, upload_sessions as captures
from testing.baseline import evidence, json_response
from testing.installation import live_api

pytestmark = [pytest.mark.integration, pytest.mark.redis]
IMAGE = {"file": ("camera.jpg", b"\xff\xd8\xffacceptance-image", "image/jpeg")}


def create(case, client=None):
    return json_response((client or case.client).post("/api/uploads/session/create", headers=case.actor("A").headers))["session_id"]


def stats(case, company="A", client=None):
    return json_response((client or case.client).get("/api/dashboard/stats", headers=case.actor(company).headers))


def test_real_server_identity_auth_and_no_disk_persistence():
    redis = get_redis()
    assert redis.ping() and redis.get("sistec:test:identity") == settings.REDIS_TEST_ID
    assert redis.config_get("appendonly")["appendonly"] == "no"
    assert redis.config_get("save")["save"] == ""
    assert redis.config_get("maxmemory-policy")["maxmemory-policy"] == "noeviction"


def test_qr_has_fixed_ttl_and_only_creator_can_read(business_case):
    case = business_case
    token = create(case)
    key = captures.upload_sessions.key(token)
    first = get_redis().pttl(key)
    assert settings.QR_SESSION_SECONDS * 1000 <= first <= (settings.QR_SESSION_SECONDS + settings.QR_EXPIRED_RETENTION_SECONDS) * 1000
    for who in (case.actor("B"), case.actor("A", "TECNICO"), case.environment.superadmin):
        assert case.client.get(f"/api/uploads/session/{token}", headers=who.headers).status_code == 404
    assert case.client.get(f"/api/uploads/session/{token}").status_code == 401
    assert case.client.post("/api/uploads/session/create").status_code == 401
    assert case.client.get(f"/api/uploads/session/{token}", headers=case.actor("A").headers).status_code == 200
    assert get_redis().pttl(key) <= first
    assert token not in key and json.loads(get_redis().get(key))["empresa_id"] == case.environment.tenants["A"].id


def test_superadmin_selects_company_and_tenant_cannot_override_it(business_case):
    case = business_case
    company_b = case.environment.tenants["B"].id
    root = case.environment.superadmin.headers
    assert case.client.post("/api/uploads/session/create", headers=root).status_code == 422
    assert case.client.post(f"/api/uploads/session/create?empresa_id={company_b}", headers=case.actor("A").headers).status_code == 403
    token = json_response(case.client.post(f"/api/uploads/session/create?empresa_id={company_b}", headers=root))["session_id"]
    response = case.client.post(f"/api/uploads/session/{token}/upload", files=IMAGE)
    assert response.status_code == 200
    assert response.json()["photo_url"].startswith(f"/static/uploads/{company_b}/")
    assert case.client.get(f"/api/uploads/session/{token}", headers=root).status_code == 200
    assert case.client.get(f"/api/uploads/session/{token}", headers=case.actor("B").headers).status_code == 404


def test_qr_expiration_and_automatic_removal(business_case, monkeypatch):
    monkeypatch.setattr(settings, "QR_SESSION_SECONDS", 2)
    monkeypatch.setattr(settings, "QR_EXPIRED_RETENTION_SECONDS", 2)
    token = create(business_case)
    key = captures.upload_sessions.key(token)
    before = set(Path(settings.STATIC_DIR).rglob("*.jpg"))
    deadline = monotonic() + 3
    while monotonic() < deadline:
        response = business_case.client.get(f"/api/uploads/session/{token}", headers=business_case.actor("A").headers)
        if response.status_code == 410:
            break
        sleep(0.05)
    assert response.status_code == 410
    assert business_case.client.post(f"/api/uploads/session/{token}/upload", files=IMAGE).status_code == 410
    assert before == set(Path(settings.STATIC_DIR).rglob("*.jpg"))
    deadline = monotonic() + 3
    while get_redis().exists(key) and monotonic() < deadline:
        sleep(0.05)
    assert not get_redis().exists(key)


def test_two_processes_share_qr_and_only_one_upload_succeeds(business_case):
    case = business_case
    with live_api("qr-first", suite="integration") as first, live_api("qr-second", suite="integration") as second:
        assert first.test_process_pid != second.test_process_pid
        token = create(case, first)
        path = f"/api/uploads/session/{token}"
        assert second.get(path, headers=case.actor("A").headers).json()["status"] == "PENDING"
        gate = Barrier(3)
        def upload(client):
            gate.wait(timeout=10)
            return client.post(path + "/upload", files=IMAGE)
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(upload, client) for client in (first, second)]
            gate.wait(timeout=10)
            responses = [f.result(timeout=10) for f in futures]
        assert sorted(r.status_code for r in responses) == [200, 409]
        completed = second.get(path, headers=case.actor("A").headers)
        assert completed.json()["status"] == "COMPLETED"
        url = completed.json()["photo_url"]
        assert url.startswith(f"/static/uploads/{case.environment.tenants['A'].id}/")
        assert first.get(url).status_code == 200
        assert first.post(path + "/upload", files=IMAGE).status_code == 409
        evidence("redis-two-process-qr", {"processes": [first.test_process_pid, second.test_process_pid],
            "upload_statuses": sorted(r.status_code for r in responses), "state": "COMPLETED", "public_photo": True})
    with live_api("qr-restarted-backend", suite="integration") as restarted:
        assert restarted.get(path, headers=case.actor("A").headers).json()["photo_url"] == url


def test_bad_image_does_not_consume_capture(business_case):
    token = create(business_case)
    path = f"/api/uploads/session/{token}/upload"
    assert business_case.client.post(path, files={"file": ("bad.jpg", b"bad", "image/jpeg")}).status_code == 400
    assert captures.upload_sessions.transition(token)["status"] == "PENDING"
    assert business_case.client.post(path, files=IMAGE).status_code == 200


def test_disk_failure_releases_only_its_claim(business_case, monkeypatch):
    token = create(business_case)
    def full_disk(*args):
        raise OSError("disk unavailable")
    with monkeypatch.context() as patch:
        patch.setattr("app.api.routes.uploads._write_image", full_disk)
        response = business_case.client.post(f"/api/uploads/session/{token}/upload", files=IMAGE)
        assert response.status_code == 507
    assert captures.upload_sessions.transition(token)["status"] == "PENDING"
    assert business_case.client.post(f"/api/uploads/session/{token}/upload", files=IMAGE).status_code == 200


def test_uncertain_completion_cannot_reopen_qr(business_case, monkeypatch):
    token = create(business_case)
    original = captures.upload_sessions.transition
    def interrupted(token, action="read", claim="", url=""):
        if action == "complete":
            # Simulate a lost acknowledgement AFTER Redis has accepted completion.
            original(token, action, claim, url)
            raise captures.CaptureError(503, "Captura temporalmente no disponible")
        return original(token, action, claim, url)
    with monkeypatch.context() as patch:
        patch.setattr(captures.upload_sessions, "transition", interrupted)
        assert business_case.client.post(f"/api/uploads/session/{token}/upload", files=IMAGE).status_code == 503
    completed = original(token)
    assert completed["status"] == "COMPLETED"
    assert business_case.client.get(completed["photo_url"]).status_code == 200
    assert business_case.client.post(f"/api/uploads/session/{token}/upload", files=IMAGE).status_code == 409


def test_worker_crash_leaves_claim_unusable_until_expiration(business_case):
    token = create(business_case)
    captures.upload_sessions.transition(token, "claim", "dead-worker")
    with pytest.raises(captures.CaptureError) as error:
        captures.upload_sessions.transition(token, "claim", "other-worker")
    assert error.value.status == 409
    with pytest.raises(captures.CaptureError):
        captures.upload_sessions.transition(token, "release", "wrong-owner")
    assert captures.upload_sessions.transition(token)["status"] == "UPLOADING"


@contextmanager
def count_aggregate_queries():
    from app.db.session import engine
    seen = []
    def record(connection, cursor, statement, params, context, many):
        if statement.lstrip().upper().startswith("SELECT") and ("count(" in statement or "sum(" in statement):
            seen.append(statement)
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_cache_hits_avoid_aggregates_and_authorize_before_hit(business_case):
    case = business_case
    with count_aggregate_queries() as queries:
        first = stats(case)
        assert len(queries) == 6
        second = stats(case)
        assert second == first and len(queries) == 6
        foreign = case.environment.tenants["B"].id
        assert case.client.get(f"/api/dashboard/stats?empresa_id={foreign}", headers=case.actor("A").headers).status_code == 403
        assert case.client.get("/api/dashboard/stats").status_code == 401
        assert len(queries) == 6


def test_caches_are_separate_for_companies_and_global(business_case):
    case = business_case
    a, b = case.environment.tenants["A"].id, case.environment.tenants["B"].id
    before_a, before_b = stats(case), stats(case, "B")
    root = case.environment.superadmin.headers
    global_before = json_response(case.client.get("/api/dashboard/stats", headers=root))
    json_response(case.client.post("/api/clients/", headers=case.actor("A").headers, json={
        "nombres": "Cache", "apellidos": "Only A", "documento": "CACHE-" + case.id, "telefono": "999999999"}), 201)
    assert stats(case)["total_clientes"] == before_a["total_clientes"] + 1
    assert stats(case, "B") == before_b
    assert json_response(case.client.get(f"/api/dashboard/stats?empresa_id={a}", headers=root)) == stats(case)
    assert json_response(case.client.get(f"/api/dashboard/stats?empresa_id={b}", headers=root)) == before_b
    assert json_response(case.client.get("/api/dashboard/stats", headers=root))["total_clientes"] == global_before["total_clientes"] + 1


def test_other_process_hits_shared_cache_and_invalidates_it(business_case):
    case = business_case
    with live_api("cache-other", suite="integration") as other:
        first = stats(case, client=other)
        with count_aggregate_queries() as queries:
            assert stats(case) == first
            assert not queries
        json_response(other.post("/api/clients/", headers=case.actor("A").headers, json={
            "nombres": "Other", "apellidos": "Worker", "documento": "WORK-" + case.id, "telefono": "999999999"}), 201)
        assert stats(case)["total_clientes"] == first["total_clientes"] + 1


def test_paid_totals_are_invalidated_on_payment_and_cancellation(business_case):
    case = business_case
    before = stats(case)["ingresos_hoy"]
    payment = json_response(case.client.post("/api/payments/", headers=case.actor("A").headers,
        json={"servicio_id": case.records["A"]["orders"]["payment"]["id"], "monto": 40, "metodo_pago": "EFECTIVO"}), 201)
    assert stats(case)["ingresos_hoy"] == before + 40
    assert case.client.patch(f"/api/payments/{payment['id']}/anular", headers=case.actor("A").headers).status_code == 200
    assert stats(case)["ingresos_hoy"] == before


def test_rollback_never_invalidates_or_publishes_uncommitted_changes(business_case):
    from app.models.client import Client
    case = business_case
    initial = stats(case)
    key = dashboard_cache.version_key(f"company-{case.environment.tenants['A'].id}")
    version = get_redis().get(key)
    with SessionLocal() as db:
        db.add(Client(empresa_id=case.environment.tenants["A"].id, nombres="Rollback", apellidos="Cache",
            documento="ROLL-" + case.id, telefono="999999999"))
        db.flush()
        assert get_redis().get(key) == version
        assert stats(case) == initial
        db.rollback()
    assert get_redis().get(key) == version and stats(case) == initial


def test_inventory_consumption_invalidates_low_stock_indicator(business_case):
    case = business_case
    before = stats(case)["productos_stock_bajo"]
    product = case.records["A"]["product"]["id"]
    order = case.records["A"]["orders"]["payment"]["id"]
    assert case.client.post(f"/api/services/{order}/products", headers=case.actor("A").headers,
        json={"producto_id": product, "cantidad": 10}).status_code == 200
    assert stats(case)["productos_stock_bajo"] == before + 1


def test_order_status_changes_invalidate_dashboard(business_case):
    case = business_case
    before = stats(case)
    order = case.records["A"]["orders"]["payment"]["id"]
    assert case.client.patch(f"/api/services/{order}/status", headers=case.actor("A").headers,
        json={"estado": "TERMINADO"}).status_code == 200
    after = stats(case)
    assert after["servicios_pendientes"] == before["servicios_pendientes"] - 1
    assert after["servicios_terminados"] == before["servicios_terminados"] + 1


def test_failed_invalidation_staleness_is_bounded_by_original_ttl(business_case, monkeypatch):
    case = business_case
    monkeypatch.setattr(settings, "DASHBOARD_CACHE_SECONDS", 1)
    before = stats(case)
    def failed_invalidation():
        raise ConnectionError("temporary outage after PostgreSQL commit")
    with monkeypatch.context() as patch:
        patch.setattr(dashboard_cache, "get_redis", failed_invalidation)
        assert case.client.post("/api/payments/", headers=case.actor("A").headers, json={
            "servicio_id": case.records["A"]["orders"]["payment"]["id"], "monto": 40, "metodo_pago": "EFECTIVO"}).status_code == 201
    sleep(1.05)
    assert stats(case)["ingresos_hoy"] == before["ingresos_hoy"] + 40


def test_real_redis_timeout_returns_controlled_qr_error_and_recovers(business_case):
    # Only the guarded, disposable test Redis can be reached here.
    redis = get_redis()
    assert redis.get("sistec:test:identity") == settings.REDIS_TEST_ID
    redis.execute_command("CLIENT", "PAUSE", 1200, "ALL")
    started = monotonic()
    response = business_case.client.post("/api/uploads/session/create", headers=business_case.actor("A").headers)
    assert response.status_code == 503
    assert monotonic() - started < 2
    sleep(1.3)
    assert create(business_case)


def test_stale_loader_cannot_publish_after_concurrent_invalidation(business_case):
    scope = f"company-{business_case.environment.tenants['A'].id}"
    dashboard_cache.invalidate({business_case.environment.tenants['A'].id})
    def old_load():
        dashboard_cache.invalidate({business_case.environment.tenants['A'].id})
        return {"total_clientes": -1}
    dashboard_cache.cached_stats(scope, old_load)
    with count_aggregate_queries() as queries:
        assert stats(business_case)["total_clientes"] >= 0
        assert len(queries) == 6


def test_ttl_is_not_extended_by_cache_reads(business_case, monkeypatch):
    monkeypatch.setattr(settings, "DASHBOARD_CACHE_SECONDS", 1)
    first = stats(business_case)
    scope = f"company-{business_case.environment.tenants['A'].id}"
    key = dashboard_cache.version_key(scope)
    generation = get_redis().get(key)
    data_keys = list(get_redis().scan_iter(key + ":" + generation + ":*"))
    assert len(data_keys) == 1
    initial_ttl = get_redis().pttl(data_keys[0])
    assert 0 < initial_ttl <= 1000
    assert stats(business_case) == first
    assert get_redis().pttl(data_keys[0]) <= initial_ttl
    sleep(1.05)
    with count_aggregate_queries() as queries:
        assert stats(business_case) == first
        assert len(queries) == 6


def test_redis_outage_preserves_business_writes_and_direct_photos(business_case, monkeypatch):
    case = business_case
    stats(case)
    def disconnected():
        raise ConnectionError("private-service-and-secret")
    with monkeypatch.context() as patch:
        patch.setattr(dashboard_cache, "get_redis", disconnected)
        patch.setattr(captures, "get_redis", disconnected)
        patch.setattr("app.api.routes.health.get_redis", disconnected)
        assert case.client.post("/api/uploads/session/create", headers=case.actor("A").headers).status_code == 503
        assert case.client.get("/health/redis").status_code == 503
        assert case.client.get("/health/ready").status_code == 200
        before = stats(case)["ingresos_hoy"]
        payment = case.client.post("/api/payments/", headers=case.actor("A").headers, json={
            "servicio_id": case.records["A"]["orders"]["payment"]["id"], "monto": 40, "metodo_pago": "EFECTIVO"})
        assert payment.status_code == 201
        assert stats(case)["ingresos_hoy"] == before + 40
        photo = json_response(case.client.post("/api/uploads/file", headers=case.actor("A").headers, files=IMAGE))
        assert case.client.get(photo["url"]).status_code == 200
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM payments WHERE id=:id"), {"id": payment.json()["id"]}).scalar_one() == 1
    evidence("redis-outage-policy", {"payment_status": 201, "qr_status": 503,
        "direct_photo_status": 200, "database_ready": True, "cache_fallback": True})


def test_redis_restart_invalidates_captures_and_cache_without_changing_postgres(business_case):
    from testing.installation import data_snapshot
    case = business_case
    token = create(case)
    initial_stats = stats(case)
    before = data_snapshot()
    redis = get_redis()
    assert redis.get("sistec:test:identity") == settings.REDIS_TEST_ID
    old_run = redis.info("server")["run_id"]
    redis.shutdown(nosave=True)
    deadline = monotonic() + 20
    while monotonic() < deadline:
        try:
            if redis.get("sistec:test:identity") == settings.REDIS_TEST_ID and redis.info("server")["run_id"] != old_run:
                break
        except (ConnectionError, TimeoutError):
            pass
        sleep(0.1)
    else:
        raise AssertionError("The disposable Redis instance did not restart")
    assert not redis.exists(captures.upload_sessions.key(token))
    assert not list(redis.scan_iter(namespace() + ":dashboard:*"))
    assert case.client.get(f"/api/uploads/session/{token}", headers=case.actor("A").headers).status_code == 404
    assert stats(case) == initial_stats
    assert create(case) != token
    assert data_snapshot() == before
    evidence("redis-restart", {"new_redis_process": True, "old_capture_invalid": True,
        "cache_rebuilt": True, "postgres_unchanged": True})
