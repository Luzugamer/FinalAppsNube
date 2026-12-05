"""Real HTTP streams, independent backend processes and disposable Redis only."""
import asyncio
from contextlib import asynccontextmanager, suppress
from copy import deepcopy
from datetime import timedelta
import json
from time import monotonic
from types import SimpleNamespace

import httpx
import pytest
from redis.exceptions import ConnectionError
from sqlalchemy import text

from app.core.redis_client import get_redis
from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models.audit import Audit
from app.models.company import Company
from app.models.service import Service, ServiceStatus
from app.models.user import User
from app.models.user_mfa import UserMfa
from app.services import live_events
from testing.baseline import json_response
from testing.installation import live_api
from tests.integration.test_transaction_atomicity import fail_insert, InjectedFailure, snapshot

pytestmark = [pytest.mark.integration, pytest.mark.live]
OVERRIDES = {"LIVE_HEARTBEAT_SECONDS": "0.1", "LIVE_COALESCE_SECONDS": "0.02"}


class StreamUnavailable(AssertionError):
    def __init__(self, status, body):
        super().__init__(f"SSE HTTP {status}: {body!r}")
        self.status = status


@asynccontextmanager
async def connection(server, headers, params=None):
    async with httpx.AsyncClient(base_url=str(server.base_url), timeout=httpx.Timeout(5, read=None)) as client:
        async with client.stream("GET", "/api/events/stream", headers=headers, params=params) as response:
            if response.status_code != 200:
                raise StreamUnavailable(response.status_code, await response.aread())
            assert response.headers["content-type"].startswith("text/event-stream")
            assert response.headers["cache-control"] == "no-store" and response.headers["x-accel-buffering"] == "no"
            queue = asyncio.Queue()
            async def read():
                kind, data = "message", []
                try:
                    async for line in response.aiter_lines():
                        if line.startswith("event:"):
                            kind = line[6:].strip()
                        elif line.startswith("data:"):
                            data.append(line[5:].strip())
                        elif not line:
                            if data:
                                await queue.put((kind, json.loads("\n".join(data))))
                            kind, data = "message", []
                finally:
                    queue.put_nowait(("closed", {}))
            reader = asyncio.create_task(read())
            async def next_event(timeout=3):
                return await asyncio.wait_for(queue.get(), timeout)
            try:
                ready = await next_event()
                assert ready[0] == "ready" and ready[1]["resync"] is True
                yield SimpleNamespace(next=next_event, queue=queue, ready=ready[1], headers=response.headers)
            finally:
                reader.cancel()
                with suppress(asyncio.CancelledError, httpx.TransportError):
                    await reader


async def no_event(stream):
    with pytest.raises(asyncio.TimeoutError):
        await stream.next(0.15)


def oid(case, label="A"):
    return case.records[label]["orders"]["payment"]["id"]


def change(case, label="A"):
    return json_response(case.client.patch(f"/api/services/{oid(case, label)}/status", headers=case.actor(label).headers,
        json={"estado": "EN_PROCESO"}))


@pytest.mark.parametrize("kind,expected", [("missing", 401), ("invalid", 401), ("query-token", 401), ("foreign", 403)])
def test_stream_authentication_and_company_scope_are_checked_before_connecting(business_case, kind, expected):
    case = business_case
    headers = case.actor("A").headers if kind == "foreign" else {"Authorization": "Bearer invalid"} if kind == "invalid" else {}
    params = {"empresa_id": case.environment.tenants["B"].id} if kind == "foreign" else {"token": "forged"} if kind == "query-token" else {}
    assert case.client.get("/api/events/stream", headers=headers, params=params).status_code == expected


def test_a_new_order_is_announced_after_commit_with_its_assigned_id(business_case):
    case = business_case
    with live_api("live-create", suite="integration", overrides=OVERRIDES) as server:
        async def scenario():
            async with connection(server, case.actor("A").headers) as stream:
                started = monotonic()
                order = case.make_order("A", "live")
                kind, event = await stream.next()
                assert kind == "invalidate" and event["service_ids"] == [order["id"]]
                assert event["company_ids"] == [case.environment.tenants["A"].id]
                assert "services" in event["topics"] and monotonic() - started < 2
                assert set(event) == {"topics", "service_ids", "company_ids", "resync"}
                assert server.get(f"/api/services/{order['id']}", headers=case.actor("A").headers).status_code == 200
        asyncio.run(scenario())


def test_uncommitted_and_rolled_back_changes_never_emit_notices(business_case):
    case = business_case
    with live_api("live-rollback", suite="integration", overrides=OVERRIDES) as server:
        async def scenario():
            async with connection(server, case.actor("A").headers) as stream:
                before = snapshot()
                with SessionLocal() as db:
                    service = db.get(Service, oid(case))
                    service.estado = ServiceStatus.EN_PROCESO
                    db.flush()
                    await no_event(stream)
                    db.rollback()
                await no_event(stream)
                with fail_insert(Audit):
                    with pytest.raises(InjectedFailure):
                        change(case)
                await no_event(stream)
                assert snapshot() == before
                change(case)
                assert (await stream.next())[0] == "invalidate"
        asyncio.run(scenario())


def test_fanout_has_one_subscription_and_company_a_never_receives_company_b(business_case):
    case = business_case
    root = case.environment.superadmin.headers
    with live_api("live-companies", suite="integration", overrides=OVERRIDES) as server:
        async def scenario():
            async with connection(server, case.actor("A").headers) as a, connection(server, case.actor("B").headers) as b, \
                    connection(server, root) as global_view, connection(server, root, {"empresa_id": case.environment.tenants["B"].id}) as filtered:
                assert get_redis().pubsub_numsub(live_events.channel())[0][1] == 1
                change(case, "A")
                assert (await a.next())[1]["service_ids"] == [oid(case)]
                assert (await global_view.next())[1]["service_ids"] == [oid(case)]
                await no_event(b)
                await no_event(filtered)
                change(case, "B")
                assert (await b.next())[1]["service_ids"] == [oid(case, "B")]
                assert (await filtered.next())[1]["company_ids"] == [case.environment.tenants["B"].id]
                assert (await global_view.next())[1]["service_ids"] == [oid(case, "B")]
                await no_event(a)
        asyncio.run(scenario())


def test_payment_notices_omit_payment_topics_and_ids_without_permission(business_case):
    case = business_case
    with live_api("live-permissions", suite="integration", overrides=OVERRIDES) as server:
        async def scenario():
            async with connection(server, case.actor("A", "TECNICO").headers) as stream:
                json_response(case.client.post("/api/payments/", headers=case.actor("A").headers,
                    json={"servicio_id": oid(case), "monto": 10, "metodo_pago": "EFECTIVO"}), 201)
                _, notice = await stream.next()
                assert notice["topics"] == ["dashboard"] and notice["service_ids"] == []
        asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["user", "company", "permissions", "mfa-version"])
def test_existing_connections_close_when_authorization_is_revoked(business_case, kind):
    case = business_case
    actor = case.actor("A", "TECNICO")
    with SessionLocal() as db:
        previous_permissions = deepcopy(db.get(User, actor.id).permisos)
    with live_api("live-revoke-" + kind, suite="integration", overrides=OVERRIDES) as server:
        async def scenario():
            async with connection(server, actor.headers) as stream:
                try:
                    with SessionLocal() as db:
                        if kind == "user": db.get(User, actor.id).activo = False
                        elif kind == "company": db.get(Company, case.environment.tenants["A"].id).activo = False
                        elif kind == "permissions": db.get(User, actor.id).permisos = {}
                        else: db.add(UserMfa(user_id=actor.id, auth_version=1, enabled=False))
                        db.commit()
                    assert (await stream.next())[0] == "session-ended"
                finally:
                    with SessionLocal() as db:
                        db.get(User, actor.id).activo = True
                        db.get(User, actor.id).permisos = previous_permissions
                        db.get(Company, case.environment.tenants["A"].id).activo = True
                        if kind == "mfa-version": db.delete(db.get(UserMfa, actor.id))
                        db.commit()
        asyncio.run(scenario())


def test_expired_tokens_close_and_streams_do_not_hold_database_transactions(business_case):
    case = business_case
    with live_api("live-expiry", suite="integration", application_name="sistec-live-check", overrides=OVERRIDES) as server:
        token = create_access_token(case.actor("A").id, "ADMIN", case.environment.tenants["A"].id, expires_delta=timedelta(seconds=2))
        async def scenario():
            async with connection(server, {"Authorization": "Bearer " + token}) as stream:
                with SessionLocal() as db:
                    assert db.execute(text("SELECT count(*) FROM pg_stat_activity WHERE application_name='sistec-live-check' AND state='idle in transaction'" )).scalar_one() == 0
                assert (await stream.next(4))[0] == "session-ended"
        asyncio.run(scenario())


def test_two_http_backend_processes_share_events_and_connection_slots_are_released(business_case):
    case = business_case
    with live_api("live-reader", suite="integration", overrides={**OVERRIDES, "LIVE_MAX_PER_USER": "1"}) as reader, \
            live_api("live-writer", suite="integration") as writer:
        async def scenario():
            async with connection(reader, case.actor("A").headers) as stream:
                async with httpx.AsyncClient(base_url=str(reader.base_url)) as client:
                    assert (await client.get("/api/events/stream", headers=case.actor("A").headers)).status_code == 429
                json_response(writer.patch(f"/api/services/{oid(case)}/status", headers=case.actor("A").headers, json={"estado": "EN_PROCESO"}))
                assert (await stream.next())[1]["service_ids"] == [oid(case)]
            await asyncio.sleep(0.1)
            async with connection(reader, case.actor("A").headers):
                pass
        asyncio.run(scenario())


def test_redis_interruption_closes_stream_and_reconnection_requests_current_state(business_case):
    case = business_case
    with live_api("live-reconnect", suite="integration", overrides=OVERRIDES) as server:
        async def scenario():
            async with connection(server, case.actor("A").headers) as stream:
                get_redis().client_kill_filter(_type="pubsub")
                assert (await stream.next())[0] == "closed"
            change(case)
            async with connection(server, case.actor("A").headers) as stream:
                assert stream.ready["resync"]
                current = json_response(server.get(f"/api/services/{oid(case)}", headers=case.actor("A").headers))
                assert current["estado"] == "EN_PROCESO"
        asyncio.run(scenario())


def test_failed_publication_never_reverts_or_reports_failure_for_a_committed_payment(business_case, monkeypatch):
    case = business_case
    def unavailable():
        raise ConnectionError("Deliberate publisher outage")
    monkeypatch.setattr(live_events, "get_redis", unavailable)
    json_response(case.client.post("/api/payments/", headers=case.actor("A").headers,
        json={"servicio_id": oid(case), "monto": 40, "metodo_pago": "EFECTIVO"}), 201)
    summary = json_response(case.client.get(f"/api/payments/service/{oid(case)}", headers=case.actor("A").headers))
    assert summary["resumen"]["total_pagado"] == 40
