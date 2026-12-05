"""Business contracts evaluated against reproducible companies A and B."""

from decimal import Decimal

import pytest
from sqlalchemy import bindparam, text

from app.db.session import SessionLocal
from testing.baseline import evidence, json_response

pytestmark = pytest.mark.integration


def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


@pytest.mark.parametrize("label", ["A", "B"])
@pytest.mark.parametrize("role", ["ADMIN", "TECNICO", "VENDEDOR"])
def test_login_keeps_role_and_company(baseline_environment, label, role):
    tenant = baseline_environment.tenants[label]
    actor = baseline_environment.login(tenant.actors[role].email)
    me = json_response(baseline_environment.client.get("/api/auth/me", headers=actor.headers))
    assert me["rol"]["nombre"] == role
    assert me["empresa_id"] == tenant.id


def test_global_superadmin_keeps_global_identity(baseline_environment):
    me = json_response(baseline_environment.client.get(
        "/api/auth/me", headers=baseline_environment.superadmin.headers,
    ))
    assert me["rol"]["nombre"] == "SUPERADMIN"
    assert me["empresa_id"] is None


@pytest.mark.parametrize("label", ["A", "B"])
def test_order_consumption_payment_invoice_pdf_and_audit(business_case, label):
    case = business_case
    records = case.records[label]
    order_id = records["orders"]["payment"]["id"]
    product_id = records["product"]["id"]
    technician = case.actor(label, "TECNICO")
    vendor = case.actor(label, "VENDEDOR")
    updated = json_response(case.client.patch(f"/api/services/{order_id}/status", headers=technician.headers, json={
        "estado": "EN_PROCESO", "diagnostico": "Diagnóstico baseline",
    }))
    assert updated["estado"] == "EN_PROCESO"
    consumed = json_response(case.client.post(f"/api/services/{order_id}/products", headers=technician.headers, json={
        "producto_id": product_id, "cantidad": 2,
    }))
    assert consumed["stock_actual"] == 8
    assert money(consumed["service_item"]["subtotal"]) == Decimal("50.00")
    for amount in (40, 110):
        json_response(case.client.post("/api/payments/", headers=vendor.headers, json={
            "servicio_id": order_id, "monto": amount, "metodo_pago": "EFECTIVO",
        }), 201)
    summary = json_response(case.client.get(f"/api/payments/service/{order_id}", headers=vendor.headers))["resumen"]
    assert money(summary["total_servicio"]) == money(summary["total_pagado"]) == Decimal("150.00")
    assert money(summary["saldo_pendiente"]) == 0
    assert summary["estado_financiero"] == "PAGADO"
    invoice = json_response(case.client.post("/api/invoices/", headers=vendor.headers, json={
        "servicio_id": order_id, "tipo_comprobante": "BOLETA", "serie": case.series,
    }), 201)
    assert money(invoice["total"]) == Decimal("150.00")
    assert len(invoice["detalles"]) == 2
    assert sum(money(item["subtotal"]) for item in invoice["detalles"]) == Decimal("150.00")
    pdf = case.client.get(f"/api/invoices/{invoice['id']}/pdf", headers=vendor.headers)
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF-") and b"%%EOF" in pdf.content[-30:]
    assert len(pdf.content) > 1000
    with SessionLocal() as db:
        movement = db.execute(text("""
            SELECT empresa_id, cantidad, tipo::text, usuario_id FROM inventory_movements
            WHERE servicio_id=:order AND producto_id=:product
        """), {"order": order_id, "product": product_id}).one()
        assert tuple(movement) == (case.environment.tenants[label].id, 2, "SALIDA", technician.id)
        assert db.execute(text("SELECT stock FROM products WHERE id=:id"), {"id": product_id}).scalar() == 8
        payments = db.execute(text("SELECT monto,usuario_id FROM payments WHERE servicio_id=:id ORDER BY monto"), {"id": order_id}).all()
        assert [(money(p.monto), p.usuario_id) for p in payments] == [(Decimal("40.00"), vendor.id), (Decimal("110.00"), vendor.id)]
    logs = json_response(case.client.get("/api/audit/", headers=case.actor(label).headers))
    with SessionLocal() as db:
        companies = db.execute(text("SELECT empresa_id FROM audit_logs WHERE id IN :ids").bindparams(
            bindparam("ids", expanding=True)), {"ids": [row["id"] for row in logs]}).scalars().all()
    assert companies and all(company == case.environment.tenants[label].id for company in companies)
    assert any(row["accion"] == "EMITIR_COMPROBANTE" and row["entidad_id"] == invoice["id"] for row in logs)
    evidence("workflow-" + case.id, {"company": label, "order_id": order_id,
        "stock_initial": 10, "stock_final": 8, "service_total": "150.00",
        "paid": "150.00", "invoice_id": invoice["id"], "pdf_bytes": len(pdf.content)})


@pytest.mark.acceptance
def test_invoice_series_and_numbers_are_independent_between_companies(business_case):
    case = business_case
    first_a = json_response(case.invoice("A"), 201)
    first_b = json_response(case.invoice("B"), 201)
    case.make_order("A", "second_invoice")
    second_a = json_response(case.invoice("A", "second_invoice", case.series.lower()), 201)
    assert (first_a["numero"], second_a["numero"], first_b["numero"]) == (1, 2, 1)
    assert first_a["serie"] == first_b["serie"] == second_a["serie"] == case.series
    evidence("series-" + case.id, {"series": case.series, "A": [1, 2], "B": [1]})


@pytest.mark.parametrize("source,target", [("A", "B"), ("B", "A")])
@pytest.mark.acceptance
def test_company_isolation_for_lists_references_finance_and_pdf(business_case, source, target):
    case = business_case
    headers = case.actor(source).headers
    other = case.records[target]
    own = case.records[source]
    other_order = other["orders"]["invoice"]["id"]
    for endpoint in ("clients", "equipment", "services", "products", "users"):
        rows = json_response(case.client.get(f"/api/{endpoint}/", headers=headers))
        assert rows and all(row["empresa_id"] == case.environment.tenants[source].id for row in rows)
    assert case.client.get(f"/api/services/{other_order}", headers=headers).status_code == 404
    assert case.client.put(f"/api/clients/{other['customer']['id']}", headers=headers,
                           json={"nombres": "No permitido"}).status_code == 404
    assert case.client.post("/api/equipment/", headers=headers, json={
        "cliente_id": other["customer"]["id"], "tipo": "Laptop", "marca": "X", "modelo": "X",
    }).status_code == 404
    assert case.client.post("/api/services/", headers=headers, json={
        "cliente_id": other["customer"]["id"], "tipo_servicio": "Test", "descripcion": "Cruce",
    }).status_code == 404
    assert case.client.post("/api/services/", headers=headers, json={
        "cliente_id": own["customer"]["id"], "usuario_responsable_id": case.actor(target, "TECNICO").id,
        "tipo_servicio": "Test", "descripcion": "Responsable externo",
    }).status_code == 400
    assert case.client.post(f"/api/services/{own['orders']['payment']['id']}/products", headers=headers, json={
        "producto_id": other["product"]["id"], "cantidad": 1,
    }).status_code == 404
    assert case.client.post("/api/payments/", headers=headers, json={
        "servicio_id": other_order, "monto": 10, "metodo_pago": "EFECTIVO",
    }).status_code == 404
    assert case.client.post("/api/invoices/", headers=headers, json={
        "servicio_id": other_order, "tipo_comprobante": "BOLETA", "serie": case.series,
    }).status_code == 404
    invoice = json_response(case.invoice(target), 201)
    for suffix in ("", "/pdf"):
        assert case.client.get(f"/api/invoices/{invoice['id']}{suffix}", headers=headers).status_code == 404
    evidence("isolation-" + case.id, {"source": source, "target": target, "cross_company_operations": "rejected"})


@pytest.mark.parametrize("amount,expected", [(0, 422), (-1, 422), (101, 400)])
def test_invalid_payments_do_not_persist(business_case, amount, expected):
    case = business_case
    order_id = case.records["A"]["orders"]["payment"]["id"]
    response = case.client.post("/api/payments/", headers=case.actor("A").headers, json={
        "servicio_id": order_id, "monto": amount, "metodo_pago": "EFECTIVO",
    })
    assert response.status_code == expected
    with SessionLocal() as db:
        assert db.execute(text("SELECT count(*) FROM payments WHERE servicio_id=:id"), {"id": order_id}).scalar() == 0


def test_cancelled_orders_reject_payments_and_invoices(business_case):
    case = business_case
    order_id = case.records["A"]["orders"]["invoice"]["id"]
    headers = case.actor("A").headers
    json_response(case.client.patch(f"/api/services/{order_id}/status", headers=headers, json={"estado": "CANCELADO"}))
    assert case.client.post("/api/payments/", headers=headers, json={
        "servicio_id": order_id, "monto": 10, "metodo_pago": "EFECTIVO",
    }).status_code == 400
    assert case.invoice("A").status_code == 400


def test_payment_cancellation_restores_balance_once(business_case):
    case = business_case
    order_id = case.records["A"]["orders"]["payment"]["id"]
    headers = case.actor("A").headers
    payment = json_response(case.client.post("/api/payments/", headers=headers, json={
        "servicio_id": order_id, "monto": 40, "metodo_pago": "EFECTIVO",
    }), 201)
    before = json_response(case.client.get(f"/api/payments/service/{order_id}", headers=headers))["resumen"]
    assert money(before["saldo_pendiente"]) == Decimal("60.00")
    json_response(case.client.patch(f"/api/payments/{payment['id']}/anular", headers=headers))
    assert case.client.patch(f"/api/payments/{payment['id']}/anular", headers=headers).status_code == 400
    after = json_response(case.client.get(f"/api/payments/service/{order_id}", headers=headers))["resumen"]
    assert money(after["saldo_pendiente"]) == Decimal("100.00")


def test_cancelled_invoice_still_occupies_order_and_number(business_case):
    case = business_case
    invoice = json_response(case.invoice("A"), 201)
    json_response(case.client.patch(f"/api/invoices/{invoice['id']}/anular", headers=case.actor("A").headers))
    assert case.invoice("A").status_code == 400
    case.make_order("A", "next_invoice")
    assert json_response(case.invoice("A", "next_invoice"), 201)["numero"] == 2


@pytest.mark.parametrize("quantity", [0, 11])
def test_invalid_consumption_does_not_change_stock_or_create_details(business_case, quantity):
    case = business_case
    records = case.records["A"]
    order_id = records["orders"]["payment"]["id"]
    assert case.client.post(f"/api/services/{order_id}/products", headers=case.actor("A", "TECNICO").headers, json={
        "producto_id": records["product"]["id"], "cantidad": quantity,
    }).status_code == (422 if quantity == 0 else 400)
    with SessionLocal() as db:
        assert db.execute(text("SELECT stock FROM products WHERE id=:id"), {"id": records["product"]["id"]}).scalar() == 10
        assert db.execute(text("SELECT count(*) FROM service_items WHERE servicio_id=:id"), {"id": order_id}).scalar() == 0
        assert db.execute(text("SELECT count(*) FROM inventory_movements WHERE servicio_id=:id"), {"id": order_id}).scalar() == 0


@pytest.mark.parametrize("role,operation", [("TECNICO", "payment"), ("VENDEDOR", "consumption")])
def test_role_permissions_are_enforced(business_case, role, operation):
    case = business_case
    order_id = case.records["A"]["orders"]["payment"]["id"]
    if operation == "payment":
        response = case.client.post("/api/payments/", headers=case.actor("A", role).headers, json={
            "servicio_id": order_id, "monto": 10, "metodo_pago": "EFECTIVO",
        })
    else:
        response = case.client.post(f"/api/services/{order_id}/products", headers=case.actor("A", role).headers, json={
            "producto_id": case.records["A"]["product"]["id"], "cantidad": 1,
        })
    assert response.status_code == 403
