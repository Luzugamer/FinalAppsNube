"""Revision 0007 on empty and populated PostgreSQL, without rewriting history."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.db.init_db import init_db
from app.db.session import SessionLocal, engine
from app.db.startup import create_bootstrap_schema, main as start_database
from app.main import app
from app.models.client import Client
from app.models.company import Company
from app.models.invoice import Invoice, InvoiceItem, InvoiceStatus, InvoiceType
from app.models.service import Service
from app.models.user import User
from testing.baseline import json_response
from testing.safety import assert_test_database

pytestmark = pytest.mark.migration


@pytest.fixture
def empty_database():
    assert_test_database(engine, "migration")

    def reset():
        # Only the explicitly guarded, discarded migration database is reset.
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        engine.dispose()

    reset()
    yield
    reset()


def config():
    backend = Path(__file__).resolve().parents[2]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "alembic"))
    return cfg


def historical_snapshot():
    with engine.connect() as connection:
        return {table: connection.execute(text(
            f"SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY id)::text,'[]') FROM {table} t"
        )).scalar_one() for table in ("invoices", "invoice_items")}


def legacy_data(unusual_series=False):
    create_bootstrap_schema()
    command.stamp(config(), "0005")
    command.upgrade(config(), "0006")
    assert "invoice_counters" not in inspect(engine).get_table_names()
    init_db()
    with SessionLocal() as db:
        author = db.query(User).filter_by(email="superadmin@sistec.com").one()
        companies = {}
        clients = {}
        for label in ("A", "B"):
            company = Company(nombre="Historical " + label, limite_usuarios=10, activo=True)
            db.add(company)
            db.flush()
            companies[label] = company.id
            client = Client(empresa_id=company.id, nombres=label, apellidos="History",
                            documento="HIST-" + label, telefono="999999999", activo=True)
            db.add(client)
            db.flush()
            clients[label] = client.id
        rows = [("A", InvoiceType.BOLETA, "B001", 2, InvoiceStatus.EMITIDO),
                ("A", InvoiceType.BOLETA, "B001", 7, InvoiceStatus.ANULADO),
                ("A", InvoiceType.BOLETA, " b001 ", 9, InvoiceStatus.ANULADO),
                ("A", InvoiceType.FACTURA, "B001", 4, InvoiceStatus.EMITIDO),
                ("A", InvoiceType.BOLETA, "B002", 15, InvoiceStatus.EMITIDO),
                ("B", InvoiceType.BOLETA, "B001", 3, InvoiceStatus.EMITIDO)]
        if unusual_series:
            rows.append(("A", InvoiceType.BOLETA, "ß" * 6, 1, InvoiceStatus.EMITIDO))
        for label, tipo, serie, numero, status in rows:
            service = Service(empresa_id=companies[label], cliente_id=clients[label],
                              tipo_servicio="Historical", descripcion="History", monto=100)
            db.add(service)
            db.flush()
            invoice = Invoice(empresa_id=companies[label], servicio_id=service.id,
                cliente_id=clients[label], usuario_id=author.id, tipo_comprobante=tipo,
                serie=serie, numero=numero, cliente_nombre=label, cliente_documento="HIST-" + label,
                subtotal=100, total=100, estado=status)
            db.add(invoice)
            db.flush()
            db.add(InvoiceItem(empresa_id=companies[label], comprobante_id=invoice.id,
                               concepto="History", cantidad=1, precio_unitario=100, subtotal=100))
        spare = Service(empresa_id=companies["A"], cliente_id=clients["A"],
                        tipo_servicio="Next", descripcion="Next", monto=100)
        db.add(spare)
        db.flush()
        spare_id = spare.id
        db.commit()
    return companies, spare_id


def test_empty_startup_applies_counter_migration_and_is_idempotent(empty_database):
    start_database()
    assert "invoice_counters" in inspect(engine).get_table_names()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009"
        assert connection.execute(text("SELECT count(*) FROM invoice_counters")).scalar_one() == 0
        users = connection.execute(text("SELECT count(*) FROM users")).scalar_one()
    start_database()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == users
    with TestClient(app) as client:
        assert client.get("/health/ready").status_code == 200


def test_populated_upgrade_preserves_history_and_continues_each_counter(empty_database):
    companies, spare_id = legacy_data()
    before = historical_snapshot()
    command.upgrade(config(), "head")
    assert historical_snapshot() == before
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT empresa_id,tipo_comprobante::text,serie,ultimo_numero FROM invoice_counters")).all()
    assert set(rows) == {(companies["A"], "BOLETA", "B001", 9),
                         (companies["A"], "FACTURA", "B001", 4),
                         (companies["A"], "BOLETA", "B002", 15),
                         (companies["B"], "BOLETA", "B001", 3)}
    with TestClient(app) as client:
        token = json_response(client.post("/api/auth/login", json={
            "email": "superadmin@sistec.com", "password": "SuperAdmin123!",
        }))["access_token"]
        invoice = json_response(client.post("/api/invoices/", headers={"Authorization": "Bearer " + token},
            json={"servicio_id": spare_id, "tipo_comprobante": "BOLETA", "serie": " b001 "}), 201)
        assert invoice["numero"] == 10 and invoice["serie"] == "B001"
    after = historical_snapshot()
    start_database()
    assert historical_snapshot() == after
    # Downgrade only removes counters; rebuilding derives the same historical maxima.
    command.downgrade(config(), "0006")
    assert historical_snapshot() == after
    command.upgrade(config(), "head")
    assert historical_snapshot() == after
    with engine.connect() as connection:
        assert connection.execute(text("SELECT ultimo_numero FROM invoice_counters WHERE empresa_id=:id AND tipo_comprobante='BOLETA' AND serie='B001'"), {"id": companies["A"]}).scalar_one() == 10


def test_invalid_historical_series_aborts_without_partial_migration(empty_database):
    legacy_data(unusual_series=True)
    before = historical_snapshot()
    with pytest.raises(RuntimeError, match="supera 10 caracteres"):
        command.upgrade(config(), "head")
    assert historical_snapshot() == before
    assert "invoice_counters" not in inspect(engine).get_table_names()
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0006"
