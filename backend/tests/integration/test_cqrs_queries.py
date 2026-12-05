"""Read projections preserve contracts, company scope and committed state."""
from contextlib import contextmanager
from decimal import Decimal

import pytest
from pydantic import BaseModel
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.db.session import SessionLocal, engine
from app.models.user import User
from app.queries import dashboard, payments, services
from app.schemas.dashboard import DashboardStats
from app.schemas.payment import PaymentListResponse, PaymentResponse
from app.schemas.service import ServiceResponse
from app.services.errors import OperationError
from testing.baseline import json_response
from tests.integration.test_transaction_atomicity import snapshot

pytestmark = pytest.mark.integration


def order_id(case, label="A"):
    return case.records[label]["orders"]["payment"]["id"]


def pay(case, amount, label="A"):
    return json_response(case.client.post("/api/payments/", headers=case.actor(label).headers, json={
        "servicio_id": order_id(case, label), "monto": amount, "metodo_pago": "EFECTIVO"}), 201)


def consume(case, quantity=2):
    return json_response(case.client.post(f"/api/services/{order_id(case)}/products", headers=case.actor("A").headers,
        json={"producto_id": case.records["A"]["product"]["id"], "cantidad": quantity}))


def query(case, db, user, kind):
    if kind == "dashboard":
        return dashboard.get_dashboard_stats(db, user)
    if kind == "services":
        return services.list_services(db, user, cliente_id=case.records["A"]["customer"]["id"])
    if kind == "service":
        return services.get_service(db, order_id(case), user)
    if kind == "payments":
        return payments.list_payments(db, user)
    return payments.get_service_payments(db, order_id(case), user)


@contextmanager
def no_writes():
    def reject(*args):
        raise AssertionError("A read handler must not flush or commit a business transaction")
    event.listen(Session, "before_flush", reject)
    event.listen(Session, "after_commit", reject)
    try:
        yield
    finally:
        event.remove(Session, "before_flush", reject)
        event.remove(Session, "after_commit", reject)


@pytest.mark.parametrize("kind", ["dashboard", "services", "service", "payments", "summary"])
def test_reads_work_in_read_only_postgresql_transactions_and_return_detached_dtos(business_case, kind):
    case = business_case
    consume(case)
    pay(case, "40.00")
    before = snapshot()
    with no_writes(), SessionLocal() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        user = db.get(User, case.actor("A").id)
        result = query(case, db, user, kind)
        assert not db.new and not db.dirty and not db.deleted
    rows = result if isinstance(result, list) else [result]
    assert rows and all(isinstance(row, BaseModel) for row in rows)
    assert all(row.model_dump(mode="json") for row in rows), "Serialization must work after the Session closes"
    assert snapshot() == before


def test_reading_dtos_cannot_mutate_the_tracked_order_or_its_consumption(business_case):
    case = business_case
    consume(case)
    before = snapshot()
    with SessionLocal() as db:
        user = db.get(User, case.actor("A").id)
        result = services.get_service(db, order_id(case), user)
        result.monto = 999
        result.items[0].cantidad = 999
        assert not db.dirty
    assert snapshot() == before


def test_summary_reads_base_consumption_and_all_payments_in_one_statement(business_case):
    case = business_case
    consume(case, 2)  # 100 base + 50 consumption
    cancelled = pay(case, "20.00")
    json_response(case.client.patch(f"/api/payments/{cancelled['id']}/anular", headers=case.actor("A").headers))
    accepted = pay(case, "40.25")
    with SessionLocal() as db:
        user = db.get(User, case.actor("A").id)
        statements = []
        def seen(connection, cursor, statement, parameters, context, executemany):
            statements.append(statement)
        event.listen(engine, "before_cursor_execute", seen)
        try:
            result = payments.get_service_payments(db, order_id(case), user)
        finally:
            event.remove(engine, "before_cursor_execute", seen)
    # Accessing user.rol may issue its existing authorization SELECT, independently of the projection.
    reads = [sql for sql in statements if "services" in sql.lower()]
    assert len(reads) == 1 and "for update" not in reads[0].lower()
    assert isinstance(result, PaymentListResponse)
    assert result.resumen.model_dump() == {"servicio_id": order_id(case), "mano_de_obra": 100.0,
        "total_productos": 50.0, "total_servicio": 150.0, "total_pagado": 40.25,
        "saldo_pendiente": 109.75, "estado_financiero": "PARCIAL"}
    assert {payment.id for payment in result.pagos} == {cancelled["id"], accepted["id"]}


def test_summary_keeps_unpaid_orders_without_payments_in_the_projection(business_case):
    case = business_case
    result = json_response(case.client.get(f"/api/payments/service/{order_id(case)}", headers=case.actor("A").headers))
    assert result["pagos"] == []
    assert result["resumen"]["total_servicio"] == 100 and result["resumen"]["saldo_pendiente"] == 100
    assert result["resumen"]["estado_financiero"] == "PENDIENTE"


@pytest.mark.parametrize("kind", ["services", "payments", "dashboard"])
def test_global_admin_filters_match_company_views_and_foreign_filters_are_rejected(business_case, kind):
    case = business_case
    pay(case, "40", "A")
    pay(case, "60", "B")
    a, b = (case.environment.tenants[label].id for label in ("A", "B"))
    handlers = {"services": services.list_services, "payments": payments.list_payments, "dashboard": dashboard.get_dashboard_stats}
    with SessionLocal() as db:
        user = db.get(User, case.actor("A").id)
        root = db.get(User, case.environment.superadmin.id)
        handler = handlers[kind]
        own = handler(db, user)
        filtered = handler(db, root, empresa_id=a)
        dump = lambda value: [row.model_dump(mode="json") for row in value] if isinstance(value, list) else value.model_dump(mode="json")
        assert dump(own) == dump(filtered)
        with pytest.raises(OperationError) as error:
            handler(db, user, empresa_id=b)
        assert error.value.status_code == 403
        if kind != "dashboard":
            global_ids = {row.id for row in handler(db, root)}
            assert {row.id for row in own} <= global_ids
            assert {row.id for row in handler(db, root, empresa_id=b)} <= global_ids


@pytest.mark.parametrize("kind", ["service", "summary"])
def test_direct_query_by_known_foreign_id_is_rejected(business_case, kind):
    case = business_case
    handler = services.get_service if kind == "service" else payments.get_service_payments
    before = snapshot()
    with SessionLocal() as db:
        user = db.get(User, case.actor("A").id)
        with pytest.raises(OperationError) as error:
            handler(db, order_id(case, "B"), user)
        assert error.value.status_code == 404
    assert snapshot() == before
