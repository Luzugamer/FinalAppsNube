"""Failures before commit must leave no partial business or audit records."""

from contextlib import contextmanager

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.db.transactions import transaction
from app.models.audit import Audit
from app.models.invoice import InvoiceItem
from app.models.user import User
from app.services.inventory_service import discount_inventory_for_service
from testing.baseline import PASSWORD, evidence, json_response

pytestmark = pytest.mark.integration

TABLES = (
    "companies", "users", "clients", "equipment", "services", "products",
    "payments", "invoices", "invoice_items", "service_items",
    "inventory_movements", "licenses", "notifications", "audit_logs", "invoice_counters",
)


class InjectedFailure(RuntimeError):
    pass


def snapshot():
    # Compare committed rows from an independent connection, excluding sequences.
    with SessionLocal() as db:
        return {table: db.execute(text(
            f"SELECT count(*), md5(coalesce(jsonb_agg(to_jsonb(t) ORDER BY "
            + ("empresa_id,tipo_comprobante,serie" if table == "invoice_counters" else "id")
            + f")::text, '[]')) FROM {table} t"
        )).one()._tuple() for table in TABLES}


@contextmanager
def fail_insert(model, predicate=lambda row: True):
    hits = []

    def fail(mapper, connection, row):
        if predicate(row):
            hits.append(True)
            raise InjectedFailure("Deliberate failure before commit")

    event.listen(model, "before_insert", fail)
    try:
        yield hits
    finally:
        event.remove(model, "before_insert", fail)


def operation(case, name):
    """Prepare prerequisites before taking the database snapshot."""
    own = case.records["A"]
    admin = case.actor("A")
    headers = admin.headers
    order = own["orders"]["payment"]["id"]
    customer = own["customer"]["id"]
    license_payload = {"categoria": "OFFICE", "nombre_producto": "Atomic Office",
                       "clave_licencia": "TEST-ONLY", "es_permanente": True}
    if name == "login":
        return "POST", "/api/auth/login", {}, {"email": admin.email, "password": PASSWORD}
    if name == "payment":
        return "POST", "/api/payments/", headers, {"servicio_id": order, "monto": 40, "metodo_pago": "EFECTIVO"}
    if name == "cancel_payment":
        payment = json_response(case.client.post("/api/payments/", headers=headers, json={
            "servicio_id": order, "monto": 40, "metodo_pago": "EFECTIVO",
        }), 201)
        return "PATCH", f"/api/payments/{payment['id']}/anular", headers, None
    if name == "invoice":
        return "POST", "/api/invoices/", headers, {"servicio_id": order, "tipo_comprobante": "BOLETA", "serie": case.series}
    if name == "cancel_invoice":
        invoice = json_response(case.invoice("A"), 201)
        return "PATCH", f"/api/invoices/{invoice['id']}/anular", headers, None
    if name == "consumption":
        return "POST", f"/api/services/{order}/products", headers, {"producto_id": own["product"]["id"], "cantidad": 2}
    if name == "client":
        return "POST", "/api/clients/", headers, {"nombres": "Atomic", "apellidos": "Client",
            "documento": f"AT{case.id}", "telefono": "999999999"}
    if name == "update_client":
        return "PUT", f"/api/clients/{customer}", headers, {"nombres": "Changed"}
    if name == "equipment":
        return "POST", "/api/equipment/", headers, {"cliente_id": customer, "tipo": "Laptop", "marca": "Test", "modelo": "Atomic"}
    if name == "product":
        return "POST", "/api/products/", headers, {"nombre": "Atomic", "categoria": "Test", "codigo": f"AT{case.id}",
            "stock": 5, "stock_minimo": 1, "precio_compra": 10, "precio_venta": 20}
    if name == "service":
        return "POST", "/api/services/", headers, {"cliente_id": customer, "tipo_servicio": "Test", "descripcion": "Atomic"}
    if name == "update_service":
        return "PATCH", f"/api/services/{order}/status", headers, {"estado": "EN_PROCESO", "diagnostico": "Changed"}
    if name == "user":
        return "POST", "/api/users/", headers, {"nombre": "Atomic", "email": f"atomic-{case.id}@example.com",
            "password": PASSWORD, "rol_id": case.environment.roles["TECNICO"]}
    if name == "update_user":
        return "PUT", f"/api/users/{case.actor('A', 'TECNICO').id}", headers, {"nombre": "Changed"}
    if name == "company":
        return "POST", "/api/companies/", case.environment.superadmin.headers, {
            "nombre": f"Atomic {case.id}", "admin_nombre": "Atomic", "admin_email": f"company-{case.id}@example.com",
            "admin_password": PASSWORD, "limite_usuarios": 10}
    if name in ("update_company", "toggle_company"):
        # Use B so a suspended company does not affect the next fixture's A writes.
        path = f"/api/companies/{case.environment.tenants['B'].id}"
        if name == "toggle_company":
            return "PATCH", path + "/toggle-status", case.environment.superadmin.headers, None
        return "PUT", path, case.environment.superadmin.headers, {"telefono": "999999998"}
    if name == "license":
        return "POST", "/api/licenses/", headers, license_payload
    if name in ("update_license", "delete_license"):
        license = json_response(case.client.post("/api/licenses/", headers=headers, json=license_payload), 201)
        if name == "delete_license":
            return "DELETE", f"/api/licenses/{license['id']}", headers, None
        return "PUT", f"/api/licenses/{license['id']}", headers, {"notas": "Changed"}
    if name == "notification":
        return "POST", "/api/notifications/send", headers, {"servicio_id": order, "mensaje": "Atomic"}
    raise AssertionError(name)


@pytest.mark.parametrize("name", [
    "login", "payment", "cancel_payment", "invoice", "cancel_invoice", "consumption",
    "client", "update_client", "equipment", "product", "service", "update_service",
    "user", "update_user", "company", "update_company", "toggle_company",
    "license", "update_license", "delete_license", "notification",
])
def test_audit_failure_rolls_back_entire_operation(business_case, name):
    method, path, headers, payload = operation(business_case, name)
    before = snapshot()
    with fail_insert(Audit) as hits:
        with pytest.raises(InjectedFailure):
            business_case.client.request(method, path, headers=headers, json=payload)
    assert hits == [True], "The intended audit failure must actually be reached"
    assert snapshot() == before


@pytest.mark.parametrize("name", [
    "login", "payment", "cancel_payment", "invoice", "cancel_invoice", "consumption",
    "client", "update_client", "equipment", "product", "service", "update_service",
    "user", "update_user", "company", "update_company", "toggle_company",
    "license", "update_license", "delete_license", "notification",
])
def test_success_commits_business_and_audit_once(business_case, name):
    method, path, headers, payload = operation(business_case, name)
    with SessionLocal() as db:
        previous_id = db.execute(text("SELECT coalesce(max(id),0) FROM audit_logs")).scalar_one()
    commits = []

    def committed(db):
        commits.append(True)

    event.listen(Session, "after_commit", committed)
    try:
        response = business_case.client.request(method, path, headers=headers, json=payload)
    finally:
        event.remove(Session, "after_commit", committed)
    assert response.status_code in (200, 201, 204), response.text
    assert commits == [True]
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM audit_logs WHERE id>:id"), {"id": previous_id}).scalar_one() == 1
    if name == "toggle_company":
        # Restore the shared company's availability for subsequent fixtures.
        json_response(business_case.client.patch(path, headers=headers))


@pytest.mark.parametrize("name", ["payment", "invoice", "consumption", "company"])
@pytest.mark.acceptance
def test_failure_after_flushing_all_changes_still_rolls_back(business_case, name):
    method, path, headers, payload = operation(business_case, name)
    before = snapshot()
    reached = []

    def fail_before_commit(db):
        db.flush()
        connection = db.connection()
        if name == "consumption":
            order_id = business_case.records["A"]["orders"]["payment"]["id"]
            product_id = business_case.records["A"]["product"]["id"]
            assert connection.execute(text("SELECT stock FROM products WHERE id=:id"), {"id": product_id}).scalar_one() == 8
            for table in ("service_items", "inventory_movements"):
                assert connection.execute(text(f"SELECT count(*) FROM {table} WHERE servicio_id=:id"), {"id": order_id}).scalar_one() == 1
        table = {"payment": "payments", "invoice": "invoices", "consumption": "service_items", "company": "companies"}[name]
        assert connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == before[table][0] + 1
        assert connection.execute(text("SELECT count(*) FROM audit_logs")).scalar_one() == before["audit_logs"][0] + 1
        reached.append(True)
        raise InjectedFailure("All SQL flushed, commit has not happened")

    event.listen(Session, "before_commit", fail_before_commit)
    try:
        with pytest.raises(InjectedFailure):
            business_case.client.request(method, path, headers=headers, json=payload)
    finally:
        event.remove(Session, "before_commit", fail_before_commit)
    after = snapshot()
    assert reached == [True] and after == before
    evidence("acceptance-rollback-" + name, {"operation": name, "failure_injected_after_flush": True,
        "before": before, "after": after})


@pytest.mark.parametrize("confirm", [False, True])
def test_inventory_helper_leaves_transaction_to_caller(business_case, confirm):
    own = business_case.records["A"]
    actor = business_case.actor("A")
    before = snapshot()
    with SessionLocal() as db:
        # Authentication can already have opened the session transaction.
        assert db.get(User, actor.id) is not None
        if confirm:
            with transaction(db):
                discount_inventory_for_service(db, own["product"]["id"], 2,
                    own["orders"]["payment"]["id"], actor.id, business_case.environment.tenants["A"].id)
        else:
            discount_inventory_for_service(db, own["product"]["id"], 2,
                own["orders"]["payment"]["id"], actor.id, business_case.environment.tenants["A"].id)
            db.flush()
            db.rollback()
    after = snapshot()
    if confirm:
        assert after["service_items"][0] == before["service_items"][0] + 1
        assert after["inventory_movements"][0] == before["inventory_movements"][0] + 1
        assert after["audit_logs"][0] == before["audit_logs"][0] + 1
        with SessionLocal() as db:
            assert db.execute(text("SELECT stock FROM products WHERE id=:id"), {"id": own["product"]["id"]}).scalar_one() == 8
    else:
        assert after == before


def test_invoice_detail_failure_rolls_back_header(business_case):
    before = snapshot()
    with fail_insert(InvoiceItem) as hits:
        with pytest.raises(InjectedFailure):
            business_case.invoice("A")
    assert hits == [True]
    assert snapshot() == before


def test_admin_insert_failure_does_not_leave_company(business_case):
    method, path, headers, payload = operation(business_case, "company")
    before = snapshot()
    with fail_insert(User, lambda row: row.email == payload["admin_email"]) as hits:
        with pytest.raises(InjectedFailure):
            business_case.client.request(method, path, headers=headers, json=payload)
    assert hits == [True]
    assert snapshot() == before


def test_login_after_failed_audit_persists_its_own_audit(business_case):
    method, path, headers, payload = operation(business_case, "login")
    user_id = business_case.actor("A").id
    with SessionLocal() as db:
        before = db.execute(text("SELECT count(*) FROM audit_logs WHERE accion='LOGIN' AND usuario_id=:id"), {"id": user_id}).scalar_one()
    with fail_insert(Audit):
        with pytest.raises(InjectedFailure):
            business_case.client.request(method, path, json=payload)
    json_response(business_case.client.request(method, path, json=payload))
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM audit_logs WHERE accion='LOGIN' AND usuario_id=:id"), {"id": user_id}).scalar_one() == before + 1
