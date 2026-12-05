"""Forty real HTTP requests competing for ten units on distinct orders."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import bindparam, text

from app.db.session import SessionLocal, engine
from testing.baseline import evidence
from testing.installation import live_api
from testing.safety import assert_test_database

pytestmark = [pytest.mark.integration, pytest.mark.concurrency, pytest.mark.acceptance]


def test_forty_unit_consumptions_accept_exactly_ten_without_partial_writes(business_case):
    assert_test_database(engine, "integration")
    case = business_case
    product = case.records["A"]["product"]["id"]
    orders = [case.make_order("A", f"acceptance-{i}")["id"] for i in range(40)]
    with engine.connect() as connection:
        assert connection.execute(text("SELECT stock FROM products WHERE id=:id"), {"id": product}).scalar_one() == 10
        instance = connection.execute(text("SELECT pg_postmaster_start_time()::text")).scalar_one()
    application_name = "acceptance-40-" + uuid4().hex[:12]
    barrier = Barrier(41, timeout=30)
    with live_api("stock-40", suite="integration", timeout=60, application_name=application_name) as client:
        gate = engine.connect()
        lock = gate.begin()
        pool = ThreadPoolExecutor(max_workers=40)

        def request(order):
            barrier.wait()
            response = client.post(f"/api/services/{order}/products", headers=case.actor("A").headers,
                json={"producto_id": product, "cantidad": 1})
            return {"order": order, "status": response.status_code, "body": response.json()}

        try:
            gate.execute(text("SELECT id FROM products WHERE id=:id FOR UPDATE"), {"id": product})
            futures = [pool.submit(request, order) for order in orders]
            barrier.wait()
            waiting = []
            deadline = monotonic() + 25
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as monitor:
                while monotonic() < deadline:
                    waiting = monitor.execute(text("""SELECT pid FROM pg_stat_activity
                        WHERE datname=current_database() AND application_name=:name
                        AND state='active' AND wait_event_type='Lock'"""), {"name": application_name}).scalars().all()
                    if len(waiting) == 40:
                        break
                    Event().wait(0.02)
            assert len(set(waiting)) == 40, "All forty requests must reach PostgreSQL before releasing the product"
            lock.rollback()
            responses = [future.result(timeout=60) for future in futures]
        finally:
            if lock.is_active:
                lock.rollback()
            gate.close()
            pool.shutdown(wait=True, cancel_futures=True)
    statuses = Counter(row["status"] for row in responses)
    accepted = {row["order"] for row in responses if row["status"] == 200}
    assert statuses == {200: 10, 400: 30}, responses
    with SessionLocal() as db:
        stock = db.execute(text("SELECT stock FROM products WHERE id=:id"), {"id": product}).scalar_one()
        items = db.execute(text("SELECT servicio_id,cantidad,empresa_id,precio_unitario,subtotal FROM service_items WHERE producto_id=:id"), {"id": product}).all()
        movements = db.execute(text("SELECT servicio_id,cantidad,empresa_id,usuario_id,tipo::text FROM inventory_movements WHERE producto_id=:id"), {"id": product}).all()
        audits = db.execute(text("""SELECT entidad_id,empresa_id,usuario_id FROM audit_logs
            WHERE accion='SALIDA_INVENTARIO' AND entidad='Service' AND entidad_id IN :orders""").bindparams(
            bindparam("orders", expanding=True)), {"orders": orders}).all()
        assert stock == 0 and len(items) == len(movements) == len(audits) == 10
        assert {row.servicio_id for row in items} == {row.servicio_id for row in movements} == {row.entidad_id for row in audits} == accepted
        company = case.environment.tenants["A"].id
        assert all(row.cantidad == 1 and row.empresa_id == company and row.precio_unitario == row.subtotal == 25 for row in items)
        assert all(row.cantidad == 1 and row.empresa_id == company and row.usuario_id == case.actor("A").id and row[4] == "SALIDA" for row in movements)
        assert all(row.empresa_id == company and row.usuario_id == case.actor("A").id for row in audits)
        assert db.execute(text("SELECT stock FROM products WHERE id=:id"), {"id": case.records["B"]["product"]["id"]}).scalar_one() == 10
    evidence("acceptance-stock-40", {"requests": 40, "distinct_orders": 40, "initial_stock": 10,
        "accepted": statuses[200], "rejected": statuses[400], "final_stock": stock,
        "items": len(items), "consumed_units": sum(row.cantidad for row in items),
        "movements": len(movements), "moved_units": sum(row.cantidad for row in movements),
        "audits": len(audits), "blocked_postgres_backends": waiting, "responses": responses,
        "test_instance_started_at": instance, "transport": "HTTP to real Uvicorn process"})
