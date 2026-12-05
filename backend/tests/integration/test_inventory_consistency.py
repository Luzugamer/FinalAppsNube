"""Real PostgreSQL consumption races, failure atomicity and historical invoices."""

from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import event, text

from app.db.session import SessionLocal, engine
from app.models.inventory import InventoryMovement
from app.models.product import Product
from app.models.service_item import ServiceItem
from app.models.user import User
from app.schemas.service import AddProductToService
from app.services.errors import OperationError
from app.services.inventory_service import consume_product
from testing.baseline import evidence, json_response
from testing.concurrency import concurrent_posts

pytestmark = pytest.mark.integration


def payload(case, order, quantity, product=None):
    return {"path": f"/api/services/{order}/products", "body": {
        "producto_id": product or case.records["A"]["product"]["id"], "cantidad": quantity}}


def consume(case, order, quantity, product=None, headers=None):
    request = payload(case, order, quantity, product)
    return case.client.post(request["path"], headers=headers or case.actor("A").headers, json=request["body"])


def stock_state(case, label="A"):
    product = case.records[label]["product"]["id"]
    with SessionLocal() as db:
        return dict(db.execute(text("""
            SELECT p.stock,
                (SELECT count(*) FROM service_items WHERE producto_id=p.id) AS items,
                (SELECT coalesce(sum(cantidad),0) FROM service_items WHERE producto_id=p.id) AS consumed,
                (SELECT count(*) FROM inventory_movements WHERE producto_id=p.id AND tipo='SALIDA') AS movements,
                (SELECT coalesce(sum(cantidad),0) FROM inventory_movements WHERE producto_id=p.id AND tipo='SALIDA') AS moved,
                (SELECT count(*) FROM audit_logs WHERE accion='SALIDA_INVENTARIO' AND entidad='Service'
                   AND entidad_id IN (SELECT id FROM services WHERE empresa_id=p.empresa_id AND cliente_id=:client)) AS audits
            FROM products p WHERE p.id=:id
        """), {"id": product, "client": case.records[label]["customer"]["id"]}).mappings().one())


@pytest.mark.concurrency
@pytest.mark.parametrize("separate_processes", [False, True], ids=["connections", "backend-processes"])
def test_parallel_orders_cannot_oversell_same_product(business_case, separate_processes):
    case = business_case
    orders = [case.records["A"]["orders"][key]["id"] for key in ("payment", "invoice")]
    result = concurrent_posts(case.actor("A").headers, [payload(case, order, 7) for order in orders],
        product_id=case.records["A"]["product"]["id"], separate_processes=separate_processes)
    assert sorted(row["status"] for row in result["responses"]) == [200, 400], result
    assert not result["database_errors"]
    state = stock_state(case)
    assert state == {"stock": 3, "items": 1, "consumed": 7, "movements": 1, "moved": 7, "audits": 1}
    if separate_processes:
        assert len({row["backend_pid"] for row in result["responses"]}) == 2
    evidence("inventory-no-oversell-" + ("processes" if separate_processes else "connections"), {"result": result, "state": state})


@pytest.mark.concurrency
def test_parallel_compatible_consumptions_match_movements_exactly(business_case):
    case = business_case
    orders = [case.records["A"]["orders"][key]["id"] for key in ("payment", "invoice")]
    result = concurrent_posts(case.actor("A").headers,
        [payload(case, orders[0], 4), payload(case, orders[1], 6)],
        product_id=case.records["A"]["product"]["id"])
    assert [row["status"] for row in result["responses"]] == [200, 200], result
    assert not result["database_errors"]
    state = stock_state(case)
    assert state == {"stock": 0, "items": 2, "consumed": 10, "movements": 2, "moved": 10, "audits": 2}
    evidence("inventory-compatible-" + case.id, {"result": result, "state": state})


@pytest.mark.parametrize("target", [InventoryMovement, ServiceItem])
def test_insert_failure_reverts_stock_item_movement_and_audit(business_case, target):
    case = business_case
    before = stock_state(case)
    reached = []

    class Failure(RuntimeError):
        pass

    def fail(*args):
        reached.append(True)
        raise Failure("Deliberate consumption insert failure")

    event.listen(target, "before_insert", fail)
    try:
        with pytest.raises(Failure):
            consume(case, case.records["A"]["orders"]["payment"]["id"], 2)
    finally:
        event.remove(target, "before_insert", fail)
    assert reached == [True] and stock_state(case) == before


def test_cached_product_is_refreshed_before_stock_and_price_checks(business_case):
    case = business_case
    order = case.records["A"]["orders"]["payment"]["id"]
    product_id = case.records["A"]["product"]["id"]
    with SessionLocal() as db:
        actor = db.get(User, case.actor("A").id)
        cached = db.get(Product, product_id)
        assert cached.stock == 10 and cached.precio_venta == Decimal("25.00")
        with engine.begin() as connection:
            connection.execute(text("UPDATE products SET precio_venta=0.10 WHERE id=:id"), {"id": product_id})
        assert json_response(consume(case, order, 8))["service_item"]["subtotal"] == 0.8
        with pytest.raises(OperationError) as failure:
            consume_product(db, order, AddProductToService(producto_id=product_id, cantidad=3), actor)
        assert failure.value.status_code == 400
        response = consume_product(db, order, AddProductToService(producto_id=product_id, cantidad=2), actor)
        assert response["service_item"]["precio_unitario"] == 0.1 and response["stock_actual"] == 0
    assert stock_state(case)["consumed"] == stock_state(case)["moved"] == 10


def test_inactive_product_is_rejected_without_writes(business_case):
    case = business_case
    with engine.begin() as connection:
        connection.execute(text("UPDATE products SET activo=false WHERE id=:id"), {"id": case.records["A"]["product"]["id"]})
    before = stock_state(case)
    assert consume(case, case.records["A"]["orders"]["payment"]["id"], 1).status_code == 404
    assert stock_state(case) == before


@pytest.mark.parametrize("label", ["A", "B"])
def test_cross_tenant_product_and_order_attempts_leave_both_inventories_intact(business_case, label):
    case = business_case
    other = "B" if label == "A" else "A"
    before = {key: stock_state(case, key) for key in ("A", "B")}
    own_order = case.records[label]["orders"]["payment"]["id"]
    other_order = case.records[other]["orders"]["payment"]["id"]
    headers = case.actor(label).headers
    assert consume(case, own_order, 1, case.records[other]["product"]["id"], headers).status_code == 404
    assert consume(case, other_order, 1, case.records[other]["product"]["id"], headers).status_code == 404
    assert {key: stock_state(case, key) for key in ("A", "B")} == before


def test_snapshot_invoice_survives_catalog_changes_and_order_cancellation(business_case):
    case = business_case
    order = case.records["A"]["orders"]["invoice"]["id"]
    json_response(consume(case, order, 2))
    invoice = json_response(case.invoice("A"), 201)
    with engine.begin() as connection:
        connection.execute(text("UPDATE products SET precio_venta=35 WHERE id=:id"), {"id": case.records["A"]["product"]["id"]})
    # An emitted invoice does not introduce a new automatic order-closing rule.
    assert json_response(consume(case, order, 1))["service_item"]["precio_unitario"] == 35
    json_response(case.client.patch(f"/api/services/{order}/status", headers=case.actor("A").headers,
        json={"estado": "CANCELADO"}))
    assert stock_state(case)["stock"] == 7
    current = json_response(case.client.get(f"/api/invoices/{invoice['id']}", headers=case.actor("A").headers))
    assert current == invoice and Decimal(current["total"]) == Decimal("150.00")


def test_prices_are_rounded_before_calculating_consumption(business_case):
    case = business_case
    product = json_response(case.client.post("/api/products/", headers=case.actor("A").headers, json={
        "nombre": "Rounded", "categoria": "Test", "codigo": "ROUND-" + case.id,
        "stock": 3, "stock_minimo": 0, "precio_compra": 0, "precio_venta": 0.005,
    }), 201)
    assert product["precio_venta"] == 0.01
    result = json_response(consume(case, case.records["A"]["orders"]["payment"]["id"], 3, product["id"]))
    assert result["service_item"]["precio_unitario"] == 0.01 and result["service_item"]["subtotal"] == 0.03


@pytest.mark.parametrize("price,quantity", [(99999999.99, 1), (50000000, 2)])
def test_overflow_is_rejected_before_any_stock_change(business_case, price, quantity):
    case = business_case
    product_id = case.records["A"]["product"]["id"]
    with engine.begin() as connection:
        connection.execute(text("UPDATE products SET precio_venta=:price WHERE id=:id"), {"price": price, "id": product_id})
    before = stock_state(case)
    assert consume(case, case.records["A"]["orders"]["payment"]["id"], quantity).status_code == 400
    assert stock_state(case) == before


def test_base_amount_cannot_make_existing_consumption_total_overflow(business_case):
    case = business_case
    order = case.records["A"]["orders"]["payment"]["id"]
    json_response(consume(case, order, 2))
    response = case.client.patch(f"/api/services/{order}/status", headers=case.actor("A").headers,
        json={"estado": "EN_PROCESO", "monto": 99999999.99})
    assert response.status_code == 400
    with SessionLocal() as db:
        assert db.execute(text("SELECT monto FROM services WHERE id=:id"), {"id": order}).scalar_one() == 100


def test_zero_price_consumption_and_invoice_remain_valid(business_case):
    case = business_case
    order = case.records["A"]["orders"]["invoice"]["id"]
    json_response(case.client.patch(f"/api/services/{order}/status", headers=case.actor("A").headers,
        json={"estado": "EN_PROCESO", "monto": 0}))
    with engine.begin() as connection:
        connection.execute(text("UPDATE products SET precio_venta=0 WHERE id=:id"), {"id": case.records["A"]["product"]["id"]})
    assert json_response(consume(case, order, 2))["service_item"]["subtotal"] == 0
    invoice = json_response(case.invoice("A"), 201)
    assert Decimal(invoice["total"]) == 0 and len(invoice["detalles"]) == 1
    assert stock_state(case)["stock"] == 8


def test_global_actor_consumption_takes_company_from_each_order(business_case):
    case = business_case
    author = case.environment.superadmin
    for label in ("A", "B"):
        order = case.records[label]["orders"]["payment"]["id"]
        product = case.records[label]["product"]["id"]
        json_response(consume(case, order, 1, product, author.headers))
        with SessionLocal() as db:
            row = db.execute(text("SELECT empresa_id,usuario_id FROM inventory_movements WHERE servicio_id=:id"), {"id": order}).one()
            assert tuple(row) == (case.environment.tenants[label].id, author.id)
        assert stock_state(case, label)["stock"] == 9


def test_other_company_consumes_while_a_product_is_locked(business_case):
    case = business_case
    gate = engine.connect()
    lock = gate.begin()
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        gate.execute(text("SELECT id FROM products WHERE id=:id FOR UPDATE"), {"id": case.records["A"]["product"]["id"]})
        response = pool.submit(consume, case, case.records["B"]["orders"]["payment"]["id"],
                               2, case.records["B"]["product"]["id"], case.actor("B").headers).result(timeout=5)
        assert response.status_code == 200
    finally:
        lock.rollback()
        gate.close()
        pool.shutdown(wait=True, cancel_futures=True)
    assert stock_state(case, "A")["stock"] == 10 and stock_state(case, "B")["stock"] == 8
