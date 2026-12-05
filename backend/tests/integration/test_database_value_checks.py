from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal
from testing.baseline import json_response

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("table,column,value", [
    ("products", "stock", -1), ("products", "stock_minimo", -1),
    ("products", "precio_compra", -1), ("products", "precio_venta", Decimal("NaN")),
    ("services", "monto", -1), ("services", "monto", Decimal("NaN")),
    ("payments", "monto", 0), ("payments", "monto", -1), ("payments", "monto", Decimal("NaN")),
    ("inventory_movements", "cantidad", 0), ("inventory_movements", "cantidad", -1),
    ("service_items", "cantidad", 0), ("service_items", "precio_unitario", -1),
    ("service_items", "subtotal", -1), ("service_items", "subtotal", 1),
    ("invoices", "total", -1), ("invoices", "total", Decimal("NaN")), ("invoices", "subtotal", -1),
    ("invoice_items", "cantidad", 0), ("invoice_items", "cantidad", Decimal("NaN")),
    ("invoice_items", "precio_unitario", -1), ("invoice_items", "subtotal", -1), ("invoice_items", "subtotal", 1),
])
def test_direct_sql_cannot_bypass_inventory_and_money_domains(business_case, table, column, value):
    case = business_case
    headers = case.actor("A").headers
    order = case.records["A"]["orders"]["invoice"]["id"]
    product = case.records["A"]["product"]["id"]
    consumed = json_response(case.client.post(f"/api/services/{order}/products", headers=headers,
        json={"producto_id": product, "cantidad": 2}))
    payment = json_response(case.client.post("/api/payments/", headers=headers,
        json={"servicio_id": order, "monto": 40, "metodo_pago": "EFECTIVO"}), 201)
    invoice = json_response(case.invoice("A"), 201)
    ids = {"products": product, "services": order, "payments": payment["id"],
           "service_items": consumed["service_item"]["id"], "invoices": invoice["id"]}
    with SessionLocal() as db:
        ids["inventory_movements"] = db.execute(text("SELECT id FROM inventory_movements WHERE servicio_id=:id"), {"id": order}).scalar_one()
        ids["invoice_items"] = next(row["id"] for row in invoice["detalles"] if row["producto_id"] is not None)
        before = db.execute(text(f"SELECT to_jsonb(t) FROM {table} t WHERE id=:id"), {"id": ids[table]}).scalar_one()
        with pytest.raises(IntegrityError) as failure:
            with db.begin_nested():
                db.execute(text(f"UPDATE {table} SET {column}=:value WHERE id=:id"), {"id": ids[table], "value": value})
        assert failure.value.orig.pgcode == "23514"
        assert failure.value.orig.diag.constraint_name.startswith("ck_values_")
    with SessionLocal() as db:
        assert db.execute(text(f"SELECT to_jsonb(t) FROM {table} t WHERE id=:id"), {"id": ids[table]}).scalar_one() == before
