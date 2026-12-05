"""Financial invariants under authorized and concurrent order mutations."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.db.session import SessionLocal, engine
from app.models.service import Service
from app.models.user import User
from app.schemas.payment import PaymentCreate
from app.services.errors import OperationError
from app.services.payment_service import register_payment
from testing.baseline import evidence, json_response
from testing.concurrency import concurrent_posts

pytestmark = pytest.mark.integration


def order_id(case, label="A"):
    return case.records[label]["orders"]["payment"]["id"]


def payment_payload(case, amount, label="A"):
    return {"path": "/api/payments/", "body": {
        "servicio_id": order_id(case, label), "monto": amount, "metodo_pago": "EFECTIVO",
    }}


def pay(case, amount, label="A", headers=None):
    payload = payment_payload(case, amount, label)
    return case.client.post(payload["path"], headers=headers or case.actor(label).headers, json=payload["body"])


def financial_state(case, label="A"):
    with SessionLocal() as db:
        return dict(db.execute(text("""
            SELECT s.monto, s.estado::text AS estado,
                s.monto + coalesce((SELECT sum(subtotal) FROM service_items WHERE servicio_id=s.id),0) AS total,
                coalesce((SELECT sum(monto) FROM payments WHERE servicio_id=s.id AND estado='PAGADO'),0) AS pagado,
                (SELECT count(*) FROM payments WHERE servicio_id=s.id) AS payments,
                (SELECT count(*) FROM audit_logs a WHERE a.accion='ANULAR_PAGO' AND a.entidad='Payment'
                    AND a.entidad_id IN (SELECT id FROM payments WHERE servicio_id=s.id)) AS cancellations
            FROM services s WHERE s.id=:id
        """), {"id": order_id(case, label)}).mappings().one())


def while_order_locked(service_id, action):
    """The action must finish before another tenant's row lock is released."""
    gate = engine.connect()
    lock = gate.begin()
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        gate.execute(text("SELECT id FROM services WHERE id=:id FOR UPDATE"), {"id": service_id})
        return pool.submit(action).result(timeout=5)
    finally:
        lock.rollback()
        gate.close()
        pool.shutdown(wait=True, cancel_futures=True)


def test_reduction_uses_consumption_and_confirmed_payments(business_case):
    case = business_case
    headers = case.actor("A").headers
    path = f"/api/services/{order_id(case)}/status"
    json_response(case.client.post(f"/api/services/{order_id(case)}/products", headers=headers,
        json={"producto_id": case.records["A"]["product"]["id"], "cantidad": 2}))
    json_response(pay(case, 120), 201)
    json_response(case.client.patch(path, headers=headers, json={"estado": "EN_PROCESO", "monto": 70}))
    before = financial_state(case)
    assert before["total"] == before["pagado"] == Decimal("120.00")
    response = case.client.patch(path, headers=headers, json={"estado": "TERMINADO", "monto": 69.99, "diagnostico": "Rejected"})
    assert response.status_code == 400
    assert financial_state(case) == before
    with SessionLocal() as db:
        row = db.get(Service, order_id(case))
        assert row.diagnostico is None and row.fecha_finalizacion is None
    # Increasing the base is allowed and restores a positive balance.
    json_response(case.client.patch(path, headers=headers, json={"estado": "EN_PROCESO", "monto": 80}))
    summary = json_response(case.client.get(f"/api/payments/service/{order_id(case)}", headers=headers))["resumen"]
    assert summary["saldo_pendiente"] == 10


def test_annulled_payment_no_longer_prevents_reduction(business_case):
    case = business_case
    payment = json_response(pay(case, 80), 201)
    json_response(case.client.patch(f"/api/payments/{payment['id']}/anular", headers=case.actor("A").headers))
    json_response(case.client.patch(f"/api/services/{order_id(case)}/status", headers=case.actor("A").headers,
        json={"estado": "EN_PROCESO", "monto": 0}))
    assert financial_state(case)["total"] == financial_state(case)["pagado"] == Decimal("0.00")


def test_cached_order_and_relationships_are_reloaded_after_lock(business_case):
    case = business_case
    with SessionLocal() as db:
        user = db.get(User, case.actor("A").id)
        cached = db.get(Service, order_id(case))
        assert cached.monto == Decimal("100.00") and cached.pagos == [] and cached.items == []
        json_response(case.client.patch(f"/api/services/{cached.id}/status", headers=case.actor("A").headers,
            json={"estado": "EN_PROCESO", "monto": 50}))
        json_response(pay(case, 40), 201)
        with pytest.raises(OperationError) as failure:
            register_payment(db, PaymentCreate(servicio_id=cached.id, monto=20, metodo_pago="EFECTIVO"), user)
        assert failure.value.status_code == 400
    state = financial_state(case)
    assert (state["total"], state["pagado"]) == (Decimal("50.00"), Decimal("40.00"))


def test_decimal_consumption_and_payments_keep_numeric_api_responses(business_case):
    case = business_case
    headers = case.actor("A").headers
    json_response(case.client.patch(f"/api/services/{order_id(case)}/status", headers=headers,
        json={"estado": "EN_PROCESO", "monto": 0.1}))
    product = json_response(case.client.post("/api/products/", headers=headers, json={
        "nombre": "Decimal", "categoria": "Test", "codigo": "DEC-" + case.id,
        "stock": 5, "stock_minimo": 1, "precio_compra": 0.05, "precio_venta": 0.1,
    }), 201)
    consumed = json_response(case.client.post(f"/api/services/{order_id(case)}/products", headers=headers,
        json={"producto_id": product["id"], "cantidad": 2}))
    assert consumed["service_item"]["subtotal"] == 0.2
    for amount in (0.1, 0.2):
        response = json_response(pay(case, amount), 201)
        assert isinstance(response["monto"], (int, float))
    state = financial_state(case)
    assert state["total"] == state["pagado"] == Decimal("0.30")


def test_invalid_catalog_price_cannot_reduce_a_paid_order_via_consumption(business_case):
    case = business_case
    headers = case.actor("A").headers
    json_response(pay(case, 100), 201)
    before = financial_state(case)
    response = case.client.post("/api/products/", headers=headers, json={
        "nombre": "Invalid price", "categoria": "Test", "codigo": "NEG-" + case.id,
        "stock": 5, "stock_minimo": 1, "precio_compra": 0, "precio_venta": -25,
    })
    assert response.status_code == 422
    assert financial_state(case) == before
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM products WHERE codigo=:code"), {"code": "NEG-" + case.id}).scalar_one() == 0


@pytest.mark.parametrize("source,target", [("A", "B"), ("B", "A")])
def test_foreign_financial_mutations_reject_before_locking(business_case, source, target):
    case = business_case
    payment = json_response(pay(case, 40, target), 201)
    before = financial_state(case, target)

    def unauthorized_requests():
        headers = case.actor(source).headers
        return [pay(case, 80, target, headers).status_code,
            case.client.patch(f"/api/payments/{payment['id']}/anular", headers=headers).status_code,
            case.client.patch(f"/api/services/{order_id(case, target)}/status", headers=headers,
                json={"estado": "EN_PROCESO", "monto": 80}).status_code]

    assert while_order_locked(order_id(case, target), unauthorized_requests) == [404, 404, 404]
    assert financial_state(case, target) == before


def test_other_company_payment_does_not_wait_for_unrelated_order(business_case):
    case = business_case
    response = while_order_locked(order_id(case, "A"), lambda: pay(case, 80, "B"))
    assert response.status_code == 201
    assert financial_state(case, "A")["pagado"] == 0
    assert financial_state(case, "B")["pagado"] == Decimal("80.00")


def test_global_superadmin_uses_parent_company_for_payment_and_audit(business_case):
    case = business_case
    actor = case.environment.superadmin
    for label in ("A", "B"):
        payment = json_response(pay(case, 40, label, actor.headers), 201)
        with SessionLocal() as db:
            row = db.execute(text("""SELECT p.empresa_id,p.usuario_id,a.empresa_id AS audit_company
                FROM payments p JOIN audit_logs a ON a.entidad='Payment' AND a.entidad_id=p.id
                AND a.accion='REGISTRAR_PAGO' WHERE p.id=:id"""), {"id": payment["id"]}).one()
            assert tuple(row) == (case.environment.tenants[label].id, actor.id, case.environment.tenants[label].id)
        json_response(case.client.patch(f"/api/payments/{payment['id']}/anular", headers=actor.headers))


@pytest.mark.concurrency
@pytest.mark.acceptance
def test_compatible_parallel_payments_both_succeed(business_case):
    case = business_case
    result = concurrent_posts(case.actor("A").headers,
        [payment_payload(case, 40), payment_payload(case, 60)], service_id=order_id(case))
    assert [r["status"] for r in result["responses"]] == [201, 201], result
    assert not result["database_errors"]
    state = financial_state(case)
    assert state["pagado"] == state["total"] == Decimal("100.00") and state["payments"] == 2
    evidence("compatible-payments-" + case.id, {"result": result, "state": state})


@pytest.mark.concurrency
@pytest.mark.acceptance
def test_simultaneous_cancellations_restore_balance_only_once(business_case):
    case = business_case
    payment = json_response(pay(case, 80), 201)
    payload = {"method": "PATCH", "path": f"/api/payments/{payment['id']}/anular"}
    result = concurrent_posts(case.actor("A").headers, [payload, payload], service_id=order_id(case))
    assert sorted(r["status"] for r in result["responses"]) == [200, 400], result
    assert not result["database_errors"]
    state = financial_state(case)
    assert state["pagado"] == 0 and state["cancellations"] == 1
    evidence("cancel-once-" + case.id, {"result": result, "state": state})


@pytest.mark.concurrency
def test_payment_and_reduction_preserve_paid_total_invariant(business_case):
    case = business_case
    update = {"method": "PATCH", "path": f"/api/services/{order_id(case)}/status",
        "body": {"estado": "EN_PROCESO", "monto": 50}}
    result = concurrent_posts(case.actor("A").headers, [payment_payload(case, 80), update], service_id=order_id(case))
    statuses = [r["status"] for r in result["responses"]]
    assert statuses in ([201, 400], [400, 200]), result
    assert not result["database_errors"]
    state = financial_state(case)
    assert (state["total"], state["pagado"]) in [(Decimal("100.00"), Decimal("80.00")), (Decimal("50.00"), Decimal("0.00"))]
    evidence("payment-vs-reduction-" + case.id, {"result": result, "state": state})


@pytest.mark.concurrency
def test_cancellation_and_new_payment_share_order_lock(business_case):
    case = business_case
    old = json_response(pay(case, 80), 201)
    cancel = {"method": "PATCH", "path": f"/api/payments/{old['id']}/anular"}
    result = concurrent_posts(case.actor("A").headers, [cancel, payment_payload(case, 80)], service_id=order_id(case))
    statuses = [r["status"] for r in result["responses"]]
    assert statuses in ([200, 201], [200, 400]), result
    assert not result["database_errors"]
    state = financial_state(case)
    assert state["cancellations"] == 1 and state["pagado"] == (80 if statuses[1] == 201 else 0)
    assert state["pagado"] <= state["total"]
    evidence("cancel-vs-payment-" + case.id, {"result": result, "state": state})


@pytest.mark.concurrency
def test_consumption_and_reduction_use_consistent_lock_order(business_case):
    case = business_case
    json_response(pay(case, 100), 201)
    consume = {"path": f"/api/services/{order_id(case)}/products", "body": {
        "producto_id": case.records["A"]["product"]["id"], "cantidad": 2}}
    update = {"method": "PATCH", "path": f"/api/services/{order_id(case)}/status",
        "body": {"estado": "EN_PROCESO", "monto": 70}}
    result = concurrent_posts(case.actor("A").headers, [consume, update], service_id=order_id(case))
    statuses = [r["status"] for r in result["responses"]]
    assert statuses in ([200, 200], [200, 400]), result
    assert not result["database_errors"]
    state = financial_state(case)
    assert state["pagado"] == 100 and state["total"] in (120, 150)
    evidence("consumption-vs-reduction-" + case.id, {"result": result, "state": state})
