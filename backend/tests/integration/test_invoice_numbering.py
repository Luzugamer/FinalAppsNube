"""Tenant counters, rollback, cancellation and controlled database conflicts."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.db.session import SessionLocal, engine
from app.models.audit import Audit
from app.models.invoice import InvoiceItem
from app.services.invoice_numbering import MAX_INVOICE_NUMBER
from testing.baseline import evidence, json_response
from testing.concurrency import concurrent_posts

pytestmark = pytest.mark.integration


def counters(case):
    with SessionLocal() as db:
        return db.execute(text("""SELECT empresa_id,tipo_comprobante::text,serie,ultimo_numero
            FROM invoice_counters WHERE empresa_id IN (:a,:b) AND serie LIKE :serie
            ORDER BY empresa_id,tipo_comprobante,serie"""), {
            "a": case.environment.tenants["A"].id, "b": case.environment.tenants["B"].id,
            "serie": case.series + "%"}).all()


def emit(case, order_id, serie=None, tipo="BOLETA", headers=None):
    return case.client.post("/api/invoices/", headers=headers or case.actor("A").headers,
        json={"servicio_id": order_id, "tipo_comprobante": tipo, "serie": serie or case.series})


@pytest.mark.parametrize("failure_point", ["details", "audit", "commit"])
def test_failed_emission_restores_existing_counter_and_retry_uses_next_number(business_case, failure_point):
    case = business_case
    first = json_response(case.invoice("A"), 201)
    second_order = case.records["A"]["orders"]["payment"]["id"]
    before = counters(case)
    target, name = {"details": (InvoiceItem, "before_insert"),
                    "audit": (Audit, "before_insert"), "commit": (Session, "before_commit")}[failure_point]
    hits = []

    class Failure(RuntimeError):
        pass

    def fail(*args):
        if failure_point == "commit":
            args[0].flush()
        hits.append(True)
        raise Failure("Deliberate emission failure")

    event.listen(target, name, fail)
    try:
        with pytest.raises(Failure):
            emit(case, second_order)
    finally:
        event.remove(target, name, fail)
    assert hits == [True] and counters(case) == before
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM invoices WHERE servicio_id=:id"), {"id": second_order}).scalar_one() == 0
    second = json_response(emit(case, second_order), 201)
    assert (first["numero"], second["numero"]) == (1, 2)


def test_known_unique_conflict_returns_409_without_partial_invoice(business_case):
    case = business_case
    json_response(case.invoice("A"), 201)
    order = case.records["A"]["orders"]["payment"]["id"]
    # Simulate a counter damaged by an out-of-band writer; uniqueness stays authoritative.
    with engine.begin() as connection:
        connection.execute(text("UPDATE invoice_counters SET ultimo_numero=0 WHERE empresa_id=:id AND serie=:serie"),
            {"id": case.environment.tenants["A"].id, "serie": case.series})
    before = counters(case)
    response = emit(case, order)
    assert response.status_code == 409
    assert "SQL" not in response.text and counters(case) == before
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM invoices WHERE servicio_id=:id"), {"id": order}).scalar_one() == 0


def test_exhausted_series_is_controlled_and_other_series_can_be_used(business_case):
    case = business_case
    json_response(case.invoice("A"), 201)
    order = case.records["A"]["orders"]["payment"]["id"]
    with engine.begin() as connection:
        connection.execute(text("UPDATE invoice_counters SET ultimo_numero=:maximum WHERE empresa_id=:id AND serie=:serie"),
            {"maximum": MAX_INVOICE_NUMBER, "id": case.environment.tenants["A"].id, "serie": case.series})
    before = counters(case)
    assert emit(case, order).status_code == 409
    assert counters(case) == before
    assert json_response(emit(case, order, case.series + "X"), 201)["numero"] == 1


@pytest.mark.parametrize("other_dimension", ["company", "type", "series"])
def test_other_counter_key_does_not_wait_for_locked_series(business_case, other_dimension):
    case = business_case
    json_response(case.invoice("A"), 201)
    if other_dimension == "company":
        action = lambda: case.invoice("B")
    else:
        order = case.records["A"]["orders"]["payment"]["id"]
        action = (lambda: emit(case, order, tipo="FACTURA")) if other_dimension == "type" else (
            lambda: emit(case, order, case.series + "X"))
    gate = engine.connect()
    lock = gate.begin()
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        gate.execute(text("SELECT ultimo_numero FROM invoice_counters WHERE empresa_id=:id AND tipo_comprobante='BOLETA' AND serie=:serie FOR UPDATE"),
            {"id": case.environment.tenants["A"].id, "serie": case.series})
        invoice = json_response(pool.submit(action).result(timeout=5), 201)
        assert invoice["numero"] == 1
    finally:
        lock.rollback()
        gate.close()
        pool.shutdown(wait=True, cancel_futures=True)
    assert len(counters(case)) == 2


@pytest.mark.parametrize("source,target", [("A", "B"), ("B", "A")])
def test_foreign_emission_does_not_reserve_a_number(business_case, source, target):
    case = business_case
    order = case.records[target]["orders"]["invoice"]["id"]
    assert emit(case, order, headers=case.actor(source).headers).status_code == 404
    assert counters(case) == []
    assert json_response(case.invoice(target), 201)["numero"] == 1


def test_global_author_uses_orders_company_for_counter_and_audit(business_case):
    case = business_case
    author = case.environment.superadmin
    for label in ("A", "B"):
        order = case.records[label]["orders"]["invoice"]["id"]
        invoice = json_response(emit(case, order, headers=author.headers), 201)
        assert invoice["numero"] == 1
        with SessionLocal() as db:
            row = db.execute(text("""SELECT i.empresa_id,a.empresa_id,i.usuario_id FROM invoices i
                JOIN audit_logs a ON a.entidad='Invoice' AND a.entidad_id=i.id AND a.accion='EMITIR_COMPROBANTE'
                WHERE i.id=:id"""), {"id": invoice["id"]}).one()
            assert tuple(row) == (case.environment.tenants[label].id, case.environment.tenants[label].id, author.id)


def test_annulled_invoice_keeps_number_and_order_without_reserving_again(business_case):
    case = business_case
    invoice = json_response(case.invoice("A"), 201)
    before = counters(case)
    json_response(case.client.patch(f"/api/invoices/{invoice['id']}/anular", headers=case.actor("A").headers))
    assert case.invoice("A").status_code == 400
    assert counters(case) == before
    next_invoice = json_response(emit(case, case.records["A"]["orders"]["payment"]["id"]), 201)
    assert next_invoice["numero"] == 2
    with SessionLocal() as db:
        assert db.execute(text("SELECT servicio_id,numero,estado::text FROM invoices WHERE id=:id"), {"id": invoice["id"]}).one() == (
            invoice["servicio_id"], 1, "ANULADO")


@pytest.mark.concurrency
def test_existing_counter_serializes_parallel_increments(business_case):
    case = business_case
    json_response(case.invoice("A"), 201)
    third_order = case.make_order("A", "third_invoice")["id"]
    orders = [case.records["A"]["orders"]["payment"]["id"], third_order]
    payloads = [{"path": "/api/invoices/", "body": {
        "servicio_id": order, "tipo_comprobante": "BOLETA", "serie": case.series,
    }} for order in orders]
    result = concurrent_posts(case.actor("A").headers, payloads, lock_invoices=True)
    assert [row["status"] for row in result["responses"]] == [201, 201], result
    assert sorted(row["body"]["numero"] for row in result["responses"]) == [2, 3]
    assert not result["database_errors"] and counters(case)[0].ultimo_numero == 3
    evidence("existing-counter-" + case.id, result)


@pytest.mark.concurrency
def test_parallel_invoice_cancellations_are_applied_once(business_case):
    case = business_case
    invoice = json_response(case.invoice("A"), 201)
    before = counters(case)
    payload = {"method": "PATCH", "path": f"/api/invoices/{invoice['id']}/anular"}
    result = concurrent_posts(case.actor("A").headers, [payload, payload], service_id=invoice["servicio_id"])
    assert sorted(row["status"] for row in result["responses"]) == [200, 400], result
    assert not result["database_errors"] and counters(case) == before
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM audit_logs WHERE entidad='Invoice' AND entidad_id=:id AND accion='ANULAR_COMPROBANTE'"), {"id": invoice["id"]}).scalar_one() == 1
