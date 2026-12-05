"""Diagnose legacy data before activating revision 0008; never infer repairs."""

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.db.init_db import init_db
from app.db.session import SessionLocal, engine
from app.db.startup import create_bootstrap_schema
from app.db.value_rules_v1 import RULES, constraint_name, diagnose_values
from app.models.client import Client
from app.models.company import Company
from app.models.inventory import InventoryMovement, MovementType
from app.models.invoice import Invoice, InvoiceItem, InvoiceType
from app.models.invoice_counter import InvoiceCounter
from app.models.payment import Payment, PaymentMethod, PaymentStatus
from app.models.product import Product
from app.models.service import Service
from app.models.service_item import ServiceItem
from app.models.user import User
from testing.baseline import evidence
from testing.safety import assert_test_database

pytestmark = pytest.mark.migration


@pytest.fixture
def legacy_values():
    assert_test_database(engine, "migration")

    def reset():
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        engine.dispose()

    reset()
    create_bootstrap_schema()
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    command.stamp(config, "0005")
    command.upgrade(config, "0007")
    init_db()
    ids = {}
    with SessionLocal() as db:
        author = db.query(User).filter_by(email="superadmin@sistec.com").one()
        for label in ("A", "B"):
            company = Company(nombre="Values " + label, limite_usuarios=10)
            db.add(company)
            db.flush()
            client = Client(empresa_id=company.id, nombres=label, apellidos="Values", documento="VAL-" + label, telefono="999999999")
            product = Product(empresa_id=company.id, nombre="Values", categoria="Test", codigo="VAL-" + label,
                stock=8, stock_minimo=1, precio_compra=10, precio_venta=25)
            db.add_all([client, product])
            db.flush()
            service = Service(empresa_id=company.id, cliente_id=client.id, tipo_servicio="Test", descripcion="Values", monto=100)
            db.add(service)
            db.flush()
            item = ServiceItem(empresa_id=company.id, servicio_id=service.id, producto_id=product.id,
                               cantidad=2, precio_unitario=25, subtotal=50)
            movement = InventoryMovement(empresa_id=company.id, servicio_id=service.id, producto_id=product.id,
                tipo=MovementType.SALIDA, cantidad=2, usuario_id=author.id)
            payment = Payment(empresa_id=company.id, servicio_id=service.id, monto=40,
                metodo_pago=PaymentMethod.EFECTIVO, estado=PaymentStatus.PAGADO, usuario_id=author.id)
            invoice = Invoice(empresa_id=company.id, servicio_id=service.id, cliente_id=client.id,
                usuario_id=author.id, tipo_comprobante=InvoiceType.BOLETA, serie="VAL", numero=1,
                cliente_nombre=label, cliente_documento="VAL-" + label, subtotal=150, total=150)
            db.add_all([item, movement, payment, invoice])
            db.flush()
            detail = InvoiceItem(empresa_id=company.id, comprobante_id=invoice.id, producto_id=product.id,
                concepto="Historical line", cantidad=2, precio_unitario=25, subtotal=50)
            db.add(detail)
            db.add(InvoiceItem(empresa_id=company.id, comprobante_id=invoice.id,
                concepto="Historical service", cantidad=1, precio_unitario=100, subtotal=100))
            db.add(InvoiceCounter(empresa_id=company.id, tipo_comprobante=InvoiceType.BOLETA, serie="VAL", ultimo_numero=1))
            db.flush()
            ids[label] = {"company": company.id, "products": product.id, "services": service.id,
                "service_items": item.id, "inventory_movements": movement.id,
                "payments": payment.id, "invoices": invoice.id, "invoice_items": detail.id}
        db.commit()
    yield config, ids
    reset()


def fingerprint():
    with engine.connect() as connection:
        tables = sorted({rule.table for rule in RULES}) + ["invoice_counters"]
        return {table: connection.execute(text(
            "SELECT md5(coalesce(jsonb_agg(to_jsonb(t) ORDER BY "
            + ("empresa_id,tipo_comprobante,serie" if table == "invoice_counters" else "id")
            + f")::text,'[]')) FROM {table} t"
        )).scalar_one() for table in tables}


def check_names():
    with engine.connect() as connection:
        return set(connection.execute(text("SELECT conname FROM pg_constraint WHERE contype='c' AND conname LIKE 'ck_values_%' AND convalidated")).scalars())


def test_clean_upgrade_adds_all_checks_without_rewriting_historical_values(legacy_values):
    config, ids = legacy_values
    before = fingerprint()
    assert check_names() == set()
    with engine.connect() as connection:
        assert diagnose_values(connection)["compatible"]
    command.upgrade(config, "head")
    assert fingerprint() == before
    assert check_names() == {constraint_name(rule) for rule in RULES}
    command.upgrade(config, "head")
    assert fingerprint() == before
    command.downgrade(config, "0007")
    assert check_names() == set() and fingerprint() == before
    command.upgrade(config, "head")
    assert fingerprint() == before


def test_incompatible_data_in_both_companies_is_reported_without_repairs(legacy_values):
    config, ids = legacy_values
    changes = {"products": "stock=-1,stock_minimo=-1,precio_compra=-1,precio_venta='NaN'::numeric",
        "services": "monto=-1", "payments": "monto=-1", "inventory_movements": "cantidad=0",
        "service_items": "cantidad=0,precio_unitario=-1,subtotal=-1",
        "invoices": "subtotal=-1,total=-1", "invoice_items": "cantidad=0,precio_unitario=-1,subtotal=-1"}
    with engine.begin() as connection:
        for table, values in changes.items():
            connection.execute(text(f"UPDATE {table} SET {values} WHERE id=:id"), {"id": ids["A"][table]})
        connection.execute(text("UPDATE products SET stock=-2 WHERE id=:id"), {"id": ids["B"]["products"]})
    before = fingerprint()
    with engine.connect() as connection:
        report = diagnose_values(connection, sample_limit=0)
        limited = diagnose_values(connection, sample_limit=1)
    assert not report["compatible"] and len(report["violations"]) == len(RULES)
    stock = next(v for v in report["violations"] if v["rule"] == "ck_values_products_stock")
    assert stock["count"] == 2 and {r["empresa_id"] for r in stock["records"]} == {ids["A"]["company"], ids["B"]["company"]}
    assert next(v for v in limited["violations"] if v["rule"] == stock["rule"])["truncated"]
    evidence("values-incompatible-existing-data", report)
    with pytest.raises(RuntimeError, match="Datos incompatibles con 0008"):
        command.upgrade(config, "head")
    assert fingerprint() == before and check_names() == set()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0007"
