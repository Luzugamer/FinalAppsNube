from decimal import Decimal

import pytest
from sqlalchemy import bindparam, text

from app.db.session import SessionLocal
from testing.baseline import evidence
from testing.concurrency import concurrent_posts

pytestmark = [pytest.mark.integration, pytest.mark.concurrency]


def invoice_snapshot(order_ids):
    with SessionLocal() as db:
        return [dict(row) for row in db.execute(text("""
            SELECT i.id,i.servicio_id,i.empresa_id,i.serie,i.numero,i.total,
                   (SELECT count(*) FROM invoice_items d WHERE d.comprobante_id=i.id) AS details
            FROM invoices i WHERE i.servicio_id IN :orders ORDER BY i.id
        """).bindparams(bindparam("orders", expanding=True)), {"orders": order_ids}).mappings()]


@pytest.mark.parametrize("separate_processes", [False, True], ids=["connections", "backend-processes"])
@pytest.mark.acceptance
def test_two_payments_cannot_exceed_the_same_balance(business_case, separate_processes):
    case = business_case
    order_id = case.records["A"]["orders"]["payment"]["id"]
    payload = {"path": "/api/payments/", "body": {
        "servicio_id": order_id, "monto": 80, "metodo_pago": "EFECTIVO",
    }}
    result = concurrent_posts(case.actor("A").headers, [payload, payload], service_id=order_id,
                              separate_processes=separate_processes)
    with SessionLocal() as db:
        payments = db.execute(text("SELECT monto FROM payments WHERE servicio_id=:id ORDER BY id"), {"id": order_id}).scalars().all()
    paid = sum(payments, Decimal("0.00"))
    result.update({"defect": "PAY-001", "order_id": order_id, "order_total": "100.00", "paid": paid,
                   "payments": payments, "acceptance": "Only one S/80 payment is accepted"})
    evidence("fixed-PAY-001-" + ("processes" if separate_processes else "connections"), result)
    statuses = sorted(r["status"] for r in result["responses"])
    assert not result["database_errors"], result["database_errors"]
    assert statuses == [201, 400] and payments == [Decimal("80.00")], result
    assert len({row["postgres_pid"] for row in result["schedule"]["blocked_requests_before_release"]}) == 2
    if separate_processes:
        assert len({row["backend_pid"] for row in result["responses"]}) == 2
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM audit_logs WHERE accion='REGISTRAR_PAGO' AND entidad_id IN (SELECT id FROM payments WHERE servicio_id=:id)"), {"id": order_id}).scalar_one() == 1


@pytest.mark.parametrize("separate_processes", [False, True], ids=["connections", "backend-processes"])
@pytest.mark.acceptance
def test_parallel_orders_in_same_series_get_different_numbers(business_case, separate_processes):
    case = business_case
    orders = [case.records["A"]["orders"][key]["id"] for key in ("payment", "invoice")]
    payloads = [{"path": "/api/invoices/", "body": {
        "servicio_id": order, "tipo_comprobante": "BOLETA", "serie": case.series,
    }} for order in orders]
    result = concurrent_posts(case.actor("A").headers, payloads, lock_invoices=True,
                              separate_processes=separate_processes)
    invoices = invoice_snapshot(orders)
    result.update({"defect": "INV-001", "series": case.series, "invoices": invoices,
                   "acceptance": "Two successful emissions with different numbers"})
    evidence("fixed-INV-001-" + ("processes" if separate_processes else "connections"), result)
    statuses = sorted(r["status"] for r in result["responses"])
    errors = result["database_errors"]
    assert all(row["details"] == 1 and row["total"] == Decimal("100.00") for row in invoices)
    assert statuses == [201, 201] and not errors, result
    assert len(invoices) == 2 and sorted(row["numero"] for row in invoices) == [1, 2]
    with SessionLocal() as db:
        assert db.execute(text("SELECT ultimo_numero FROM invoice_counters WHERE empresa_id=:company AND tipo_comprobante='BOLETA' AND serie=:serie"), {
            "company": case.environment.tenants["A"].id, "serie": case.series}).scalar_one() == 2
    if separate_processes:
        assert len({row["backend_pid"] for row in result["responses"]}) == 2


@pytest.mark.parametrize("separate_processes", [False, True], ids=["connections", "backend-processes"])
@pytest.mark.acceptance
def test_parallel_emissions_for_same_order_are_rejected_cleanly(business_case, separate_processes):
    case = business_case
    order_id = case.records["A"]["orders"]["invoice"]["id"]
    # Different series prevent the numbering index from masking the order race.
    payloads = [{"path": "/api/invoices/", "body": {
        "servicio_id": order_id, "tipo_comprobante": "BOLETA", "serie": case.series + suffix,
    }} for suffix in ("X", "Y")]
    result = concurrent_posts(case.actor("A").headers, payloads, service_id=order_id,
                              separate_processes=separate_processes)
    invoices = invoice_snapshot([order_id])
    result.update({"defect": "INV-002", "order_id": order_id, "invoices": invoices,
                   "acceptance": "One invoice and one controlled 400/409 rejection"})
    evidence("fixed-INV-002-" + ("processes" if separate_processes else "connections"), result)
    statuses = sorted(r["status"] for r in result["responses"])
    errors = result["database_errors"]
    assert len(invoices) == 1 and invoices[0]["details"] == 1
    assert statuses == [201, 400] and not errors, result
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM invoice_counters WHERE empresa_id=:company AND serie IN (:x,:y)"), {
            "company": case.environment.tenants["A"].id, "x": case.series + "X", "y": case.series + "Y"}).scalar_one() == 1
    if separate_processes:
        assert len({row["backend_pid"] for row in result["responses"]}) == 2
