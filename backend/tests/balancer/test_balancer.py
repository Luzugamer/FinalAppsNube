import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import socket
from time import monotonic, sleep, time
from uuid import uuid4

import httpx
import pyotp
import pytest
from sqlalchemy import text

from app.db.session import SessionLocal
from testing.baseline import PASSWORD, evidence, json_response
from tests.integration.test_live_streams import connection, StreamUnavailable

pytestmark = pytest.mark.balancer
BASE = "http://gateway-balanced:8080"
PNG = b"\x89PNG\r\n\x1a\n" + b"balancer-image"


@asynccontextmanager
async def reconnecting_connection(server, headers):
    """Like the browser: retry only SSE GET setup failures, never business commands."""
    deadline = monotonic() + 15
    while True:
        manager = connection(server, headers)
        try:
            stream = await manager.__aenter__()
            break
        except StreamUnavailable as error:
            if error.status not in (502, 503, 504) or monotonic() >= deadline:
                raise
            await asyncio.sleep(0.25)
    try:
        yield stream
    finally:
        await manager.__aexit__(None, None, None)


def order(case, label="A"):
    return case.records[label]["orders"]["payment"]["id"]


def direct_replicas():
    addresses = sorted({record[4][0] for record in socket.getaddrinfo("backend-balanced", 8000, type=socket.SOCK_STREAM)})
    assert len(addresses) == 2
    return [f"http://{address}:8000" for address in addresses]


def control(action):
    directory = Path(os.environ["TEST_REPORT_DIR"])
    identifier = uuid4().hex
    request = directory / "balancer-control-request.json"
    temporary = request.with_suffix(".tmp")
    temporary.write_text(json.dumps({"id": identifier, "action": action}))
    temporary.replace(request)
    response = directory / "balancer-control-response.json"
    deadline = monotonic() + 90
    while monotonic() < deadline:
        try:
            result = json.loads(response.read_text(encoding="utf-8-sig"))
        except (FileNotFoundError, json.JSONDecodeError):
            # A Windows bind mount can expose a brief gap while replacing the reply.
            result = {}
        if result.get("id") == identifier:
            assert result["ok"]
            return result
        sleep(0.1)
    raise AssertionError("El supervisor local no completÃ³ la operaciÃ³n de pruebas")


def test_requests_reach_both_replicas_and_keep_a_single_request_id(business_case):
    case = business_case
    seen = set()
    for i in range(20):
        identifier = f"balanced-{case.id}-{i}"
        response = case.client.get("/__test/context", headers={**case.actor("A").headers, "X-Request-ID": identifier})
        data = json_response(response)
        seen.add(data["instance"])
        assert data["request_id"] == response.headers["x-request-id"] == identifier
        assert len(response.headers.get_list("x-request-id")) == 1
    assert len(seen) == 2
    evidence("balancer-replicas", {"instances": sorted(seen), "request_id_preserved": True})


def test_proxy_overwrites_forged_forwarded_headers_and_metrics_are_private(business_case):
    case = business_case
    forged = {**case.actor("A").headers, "X-Forwarded-Proto": "https", "X-Forwarded-For": "8.8.8.8"}
    response = json_response(case.client.get("/__test/context", headers=forged))
    assert response["scheme"] == "http" and response["client"] != "8.8.8.8"
    assert case.client.get("/metrics").status_code == 404
    for base in direct_replicas():
        with httpx.Client(base_url=base, trust_env=False) as direct:
            result = json_response(direct.get("/__test/context", headers=forged))
            assert result["scheme"] == "http" and result["client"] != "8.8.8.8"
            assert direct.get("/metrics").status_code == 401
            assert direct.get("/metrics", headers={"Authorization": "Bearer test-metrics-token-only"}).status_code == 200


def test_transient_get_failure_is_retried_on_the_other_replica(business_case):
    case = business_case
    failed = json_response(case.client.get("/__test/context", headers=case.actor("A").headers))["instance"]
    retried = False
    for _ in range(12):
        response = case.client.get("/__test/transient-read", headers={**case.actor("A").headers,
            "X-Test-Fail-Instance": failed})
        assert json_response(response)["instance"] != failed
        retried |= "," in response.headers["x-sistec-upstream"]
    assert retried, "The test must exercise an actual upstream retry"


def test_qr_photo_and_pdf_work_across_replicas_without_affinity(business_case):
    case = business_case
    first, second = direct_replicas()
    with httpx.Client(base_url=first, trust_env=False) as a, httpx.Client(base_url=second, trust_env=False) as b:
        session = json_response(a.post("/api/uploads/session/create", headers=case.actor("A").headers))
        result = json_response(b.post(f"/api/uploads/session/{session['session_id']}/upload", files={"file": ("photo.png", PNG, "image/png")}))
        status = json_response(a.get(f"/api/uploads/session/{session['session_id']}", headers=case.actor("A").headers))
        assert status["photo_url"] == result["photo_url"]
        assert a.get(result["photo_url"]).content == b.get(result["photo_url"]).content == PNG
        assert b.post(f"/api/uploads/session/{session['session_id']}/upload", files={"file": ("again.png", PNG, "image/png")}).status_code == 409
        assert b.get(f"/api/uploads/session/{session['session_id']}", headers=case.actor("B").headers).status_code == 404
        invoice = json_response(a.post("/api/invoices/", headers=case.actor("A").headers,
            json={"servicio_id": order(case), "tipo_comprobante": "BOLETA", "serie": case.series}), 201)
        pdf = b.get(f"/api/invoices/{invoice['id']}/pdf", headers=case.actor("A").headers)
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        assert b.get(f"/api/invoices/{invoice['id']}/pdf", headers=case.actor("B").headers).status_code == 404


def test_mfa_challenges_and_single_use_recovery_work_across_replicas(business_case):
    case = business_case
    email = f"balanced-mfa-{case.id}@example.com"
    json_response(case.client.post("/api/users/", headers=case.actor("A").headers, json={"nombre": "Balanced MFA", "email": email,
        "password": PASSWORD, "rol_id": case.environment.roles["TECNICO"]}), 201)
    first, second = direct_replicas()
    with httpx.Client(base_url=first, trust_env=False) as a, httpx.Client(base_url=second, trust_env=False) as b:
        login = json_response(a.post("/api/auth/login", json={"email": email, "password": PASSWORD}))
        headers = {"Authorization": "Bearer " + login["access_token"]}
        enrollment = json_response(a.post("/api/auth/mfa/enrollment/start", headers=headers, json={"password": PASSWORD}))
        factor = json_response(b.post("/api/auth/mfa/enrollment/confirm", headers=headers,
            json={"enrollment_id": enrollment["enrollment_id"], "code": pyotp.TOTP(enrollment["secret"]).now()}))
        challenge = json_response(a.post("/api/auth/login", json={"email": email, "password": PASSWORD}))
        payload = {"challenge_id": challenge["challenge_id"], "code": factor["recovery_codes"][0], "use_recovery": True}
        assert json_response(b.post("/api/auth/mfa/verify-login", json=payload))["mfa_verified"]
        assert a.post("/api/auth/mfa/verify-login", json=payload).status_code == 409
        another = json_response(a.post("/api/auth/login", json={"email": email, "password": PASSWORD}))
        assert b.post("/api/auth/mfa/verify-login", json={**payload, "challenge_id": another["challenge_id"]}).status_code == 401


def test_concurrent_payments_keep_the_same_balance_lock_on_both_replicas(business_case):
    case = business_case
    bases = direct_replicas()
    def pay(base):
        with httpx.Client(base_url=base, timeout=20, trust_env=False) as client:
            return client.post("/api/payments/", headers=case.actor("A").headers,
                json={"servicio_id": order(case), "monto": 80, "metodo_pago": "EFECTIVO"}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(pay, bases)) == [201, 400]
    summary = json_response(case.client.get(f"/api/payments/service/{order(case)}", headers=case.actor("A").headers))
    assert summary["resumen"]["total_pagado"] == 80 and summary["resumen"]["saldo_pendiente"] == 20
    assert case.client.get(f"/api/payments/service/{order(case,'B')}", headers=case.actor("A").headers).status_code == 404


def test_concurrent_consumption_and_invoice_numbers_are_safe_across_replicas(business_case):
    case = business_case
    bases = direct_replicas()
    def consume(i):
        with httpx.Client(base_url=bases[i % 2], timeout=30, trust_env=False) as client:
            return client.post(f"/api/services/{order(case)}/products", headers=case.actor("A").headers,
                json={"producto_id": case.records["A"]["product"]["id"], "cantidad": 1}).status_code
    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(consume, range(40)))
    assert results.count(200) == 10 and results.count(400) == 30
    product = json_response(case.client.get("/api/products/", headers=case.actor("A").headers))
    assert next(p for p in product if p["id"] == case.records["A"]["product"]["id"])["stock"] == 0
    def invoice(i):
        service = order(case) if i == 0 else case.records["A"]["orders"]["invoice"]["id"]
        with httpx.Client(base_url=bases[i], timeout=20, trust_env=False) as client:
            return json_response(client.post("/api/invoices/", headers=case.actor("A").headers,
                json={"servicio_id": service, "tipo_comprobante": "BOLETA", "serie": case.series}), 201)
    with ThreadPoolExecutor(max_workers=2) as pool:
        issued = list(pool.map(invoice, range(2)))
    assert {item["numero"] for item in issued} == {1, 2}


@pytest.mark.parametrize("method", ["POST", "PATCH", "PUT", "DELETE"])
def test_ambiguous_write_response_is_not_retried_by_the_proxy(business_case, method):
    case = business_case
    response = case.client.request(method, "/__test/commit-and-fail", headers=case.actor("A").headers,
        json={"servicio_id": order(case), "monto": 10, "metodo_pago": "EFECTIVO"})
    assert response.status_code == 503
    assert "," not in response.headers["x-sistec-upstream"]
    summary = json_response(case.client.get(f"/api/payments/service/{order(case)}", headers=case.actor("A").headers))
    assert len(summary["pagos"]) == 1 and summary["resumen"]["total_pagado"] == 10


def test_sse_is_not_buffered_and_cross_process_notices_keep_company_isolation(business_case):
    case = business_case
    first, second = direct_replicas()
    async def scenario():
        with httpx.Client(base_url=BASE) as gateway:
            async with connection(gateway, case.actor("A").headers) as stream:
                with httpx.Client(base_url=second, trust_env=False) as writer:
                    json_response(writer.patch(f"/api/services/{order(case)}/status", headers=case.actor("A").headers, json={"estado": "EN_PROCESO"}))
                assert (await stream.next())[1]["service_ids"] == [order(case)]
                with httpx.Client(base_url=first, trust_env=False) as writer:
                    json_response(writer.patch(f"/api/services/{order(case,'B')}/status", headers=case.actor("B").headers, json={"estado": "EN_PROCESO"}))
                with pytest.raises(asyncio.TimeoutError):
                    await stream.next(0.2)
    asyncio.run(scenario())


def test_new_requests_continue_after_one_replica_stops_and_it_can_rejoin(business_case):
    case = business_case
    # Repeated membership changes exercise the DNS update/connect-timeout race.
    # Each client GET must succeed directly; the test adds no client retries.
    for _ in range(3):
        try:
            control("stop")
            instances = {json_response(case.client.get("/__test/context", headers=case.actor("A").headers))["instance"] for _ in range(8)}
            assert len(instances) == 1
            assert case.client.get(f"/api/services/{order(case,'B')}", headers=case.actor("A").headers).status_code == 404
        finally:
            control("start")
        deadline = monotonic() + 20
        seen = set()
        while monotonic() < deadline and len(seen) != 2:
            response = case.client.get("/__test/context", headers=case.actor("A").headers)
            if response.status_code == 200: seen.add(response.json()["instance"])
            sleep(0.1)
        assert len(seen) == 2


def test_dns_refresh_recovers_a_recreated_replica_with_a_different_ip(business_case):
    case = business_case
    answer = control("recreate")
    assert answer["details"]["old_address"] != answer["details"]["new_address"]
    deadline = monotonic() + 20
    seen = set()
    while monotonic() < deadline and len(seen) != 2:
        response = case.client.get("/__test/context", headers=case.actor("A").headers)
        if response.status_code == 200: seen.add(response.json()["instance"])
        sleep(0.1)
    assert len(seen) == 2
    evidence("balancer-dns-recreation", {"different_ip": True, "both_instances_rejoined": True})


def test_open_sse_recovers_through_the_gateway_when_its_replica_is_stopped(business_case):
    case = business_case
    async def scenario():
        with httpx.Client(base_url=BASE) as gateway:
            async with connection(gateway, case.actor("A").headers) as first, connection(gateway, case.actor("A").headers) as second:
                assert first.headers["x-sistec-upstream"] != second.headers["x-sistec-upstream"]
                try:
                    answer = control("stop")
                    stopped = answer["details"]["stopped_address"] + ":8000"
                    first_target = first.headers["x-sistec-upstream"].split(",")[-1].strip()
                    lost, survivor = (first, second) if first_target == stopped else (second, first)
                    assert (await lost.next())[0] == "closed"
                    # Match React's recovery: reconnect and refresh before issuing another command.
                    async with reconnecting_connection(gateway, case.actor("A").headers) as replacement:
                        assert replacement.ready["resync"]
                        current = json_response(case.client.get(f"/api/services/{order(case)}", headers=case.actor("A").headers))
                        assert current["estado"] == "RECIBIDO"
                        json_response(case.client.patch(f"/api/services/{order(case)}/status", headers=case.actor("A").headers,
                            json={"estado": "EN_PROCESO"}))
                        assert (await survivor.next())[1]["service_ids"] == [order(case)]
                        assert (await replacement.next())[1]["service_ids"] == [order(case)]
                        current = json_response(case.client.get(f"/api/services/{order(case)}", headers=case.actor("A").headers))
                        assert current["estado"] == "EN_PROCESO"
                finally:
                    control("start")
    asyncio.run(scenario())
