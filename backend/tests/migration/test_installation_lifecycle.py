"""Fresh install, legacy upgrade and second startup through real processes."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from app.core.security import get_password_hash
from app.db.init_db import init_db
from app.db.session import SessionLocal, engine
from app.db.startup import create_bootstrap_schema
from app.models.audit import Audit
from app.models.client import Client
from app.models.company import Company
from app.models.equipment import Equipment
from app.models.inventory import InventoryMovement, MovementType
from app.models.invoice import Invoice, InvoiceItem, InvoiceStatus, InvoiceType
from app.models.license import License
from app.models.notification import Notification
from app.models.payment import Payment, PaymentMethod, PaymentStatus
from app.models.product import Product
from app.models.role import Role
from app.models.service import Service
from app.models.service_item import ServiceItem
from app.models.user import User
from testing.baseline import evidence, json_response
from testing.installation import data_snapshot, live_api, seed_sequence_state, startup
from testing.safety import assert_test_database

pytestmark = [pytest.mark.migration, pytest.mark.installation]
PASSWORD = "Installation123!"
LOCAL_ACCOUNTS = [("superadmin@sistec.com", "SuperAdmin123!", "SUPERADMIN"),
    ("admin@sistec.com", "Admin123!", "ADMIN"), ("tecnico@sistec.com", "Tecnico123!", "TECNICO"),
    ("vendedor@sistec.com", "Vendedor123!", "VENDEDOR")]


@pytest.fixture(autouse=True)
def empty_installation():
    assert_test_database(engine, "migration")

    def reset():
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        engine.dispose()

    reset()
    yield
    reset()


def config():
    return Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))


def login(client, email="superadmin@sistec.com", password="SuperAdmin123!"):
    result = json_response(client.post("/api/auth/login", json={"email": email, "password": password}))
    return result, {"Authorization": "Bearer " + result["access_token"]}


def prepare_history(revision):
    create_bootstrap_schema()
    init_db()
    tenants = {}
    with SessionLocal() as db:
        root = db.query(User).filter_by(email="superadmin@sistec.com").one()
        admin_role = db.query(Role).filter_by(nombre="ADMIN").one()
        # Seeded records edited by operators must remain edited after boot.
        technician = db.query(User).filter_by(email="tecnico@sistec.com").one()
        technician.nombre = "Técnico personalizado"
        technician.password_hash = get_password_hash(PASSWORD)
        db.query(User).filter_by(email="vendedor@sistec.com").one().activo = False
        db.query(Product).filter_by(codigo="REP-001", empresa_id=1).one().stock = 9
        db.query(Company).filter_by(id=1).one().nombre = "Empresa local personalizada"
        db.query(License).filter_by(clave_licencia="KASP-2026-X892", empresa_id=1).one().notas = "Notas personalizadas"
        for label in ("A", "B"):
            company = Company(nombre="Startup " + label, limite_usuarios=10)
            db.add(company)
            db.flush()
            actor = User(empresa_id=company.id, rol_id=admin_role.id, nombre="Existing " + label,
                email=f"startup-{label.lower()}@example.com", password_hash=get_password_hash(PASSWORD), activo=True,
                permisos={"custom": {"preserve": True}})
            client = Client(empresa_id=company.id, nombres=label, apellidos="Startup", documento="BOOT-" + label, telefono="999999999")
            product = Product(empresa_id=company.id, nombre="Existing", categoria="Test", codigo="BOOT-" + label,
                stock=8, stock_minimo=1, precio_compra=10, precio_venta=25)
            db.add_all([actor, client, product])
            db.flush()
            equipment = Equipment(empresa_id=company.id, cliente_id=client.id, tipo="Laptop", marca="Test", modelo="History")
            db.add(equipment)
            db.flush()
            invoice_numbers = (7, 11) if label == "A" else (3,)
            for number in invoice_numbers:
                service = Service(empresa_id=company.id, cliente_id=client.id, equipo_id=equipment.id,
                    usuario_responsable_id=actor.id, tipo_servicio="Repair", descripcion="History", monto=100)
                db.add(service)
                db.flush()
                db.add(ServiceItem(empresa_id=company.id, servicio_id=service.id, producto_id=product.id,
                    cantidad=2, precio_unitario=25, subtotal=50))
                db.add(InventoryMovement(empresa_id=company.id, servicio_id=service.id, producto_id=product.id,
                    tipo=MovementType.SALIDA, cantidad=2, usuario_id=actor.id))
                db.add(Payment(empresa_id=company.id, servicio_id=service.id, monto=40,
                    metodo_pago=PaymentMethod.EFECTIVO, estado=PaymentStatus.PAGADO, usuario_id=actor.id))
                invoice = Invoice(empresa_id=company.id, servicio_id=service.id, cliente_id=client.id,
                    usuario_id=actor.id, tipo_comprobante=InvoiceType.BOLETA, serie="BOOT", numero=number,
                    estado=InvoiceStatus.ANULADO if number == 7 else InvoiceStatus.EMITIDO,
                    cliente_nombre="Historical " + label, cliente_documento="BOOT-" + label, subtotal=150, total=150)
                db.add(invoice)
                db.flush()
                db.add_all([InvoiceItem(empresa_id=company.id, comprobante_id=invoice.id, concepto="Labor",
                    cantidad=1, precio_unitario=100, subtotal=100),
                    InvoiceItem(empresa_id=company.id, comprobante_id=invoice.id, concepto="Part", producto_id=product.id,
                    cantidad=2, precio_unitario=25, subtotal=50)])
                db.add(Notification(empresa_id=company.id, cliente_id=client.id, servicio_id=service.id,
                    tipo="INTERNA", mensaje="Historical", estado="ENVIADO"))
                db.add(Audit(empresa_id=company.id, usuario_id=root.id, accion="HISTORY", entidad="Service",
                    entidad_id=service.id, descripcion="Preserve this row"))
            spare = Service(empresa_id=company.id, cliente_id=client.id, equipo_id=equipment.id,
                tipo_servicio="Repair", descripcion="Next invoice", monto=100)
            db.add(spare)
            db.flush()
            tenants[label] = {"company": company.id, "client": client.id, "spare_order": spare.id,
                              "email": actor.email, "actor": actor.id}
        db.commit()
    # This simulates the pre-0006 detail layout, rather than editing old revisions.
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE service_items DROP COLUMN empresa_id CASCADE"))
        connection.execute(text("ALTER TABLE invoice_items DROP COLUMN empresa_id CASCADE"))
    if revision is not None:
        command.stamp(config(), "0005")
        if revision != "0005":
            command.upgrade(config(), revision)
    return tenants


def test_fresh_install_has_latest_schema_and_working_local_accounts():
    startup("fresh")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009"
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 4
        assert connection.execute(text("SELECT count(*) FROM roles")).scalar_one() == 4
        assert connection.execute(text("SELECT count(*) FROM pg_constraint WHERE conname LIKE 'ck_values_%' AND convalidated")).scalar_one() == 17
    verified = []
    with live_api("fresh") as client:
        for email, password, role in LOCAL_ACCOUNTS:
            result, headers = login(client, email, password)
            assert result["rol"] == role
            assert result["empresa_id"] == (None if role == "SUPERADMIN" else 1)
            assert client.get("/api/auth/me", headers=headers).status_code == 200
            verified.append({"email": email, "role": role, "company": result["empresa_id"]})
    evidence("installation-fresh", {"revision": "0009", "ready": True, "accounts": verified})


@pytest.mark.parametrize("revision", [None, "0005", "0006", "0007"], ids=["unversioned", "0005", "0006", "0007"])
def test_previous_data_upgrade_and_second_process_start_preserve_history(revision):
    label = "history-" + (revision or "unversioned")
    tenants = prepare_history(revision)
    original = data_snapshot()
    startup(label + "-upgrade")
    assert data_snapshot(original) == original
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009"
        assert connection.execute(text("SELECT count(*) FROM invoice_items d JOIN invoices i ON i.id=d.comprobante_id WHERE d.empresa_id<>i.empresa_id")).scalar_one() == 0
    with live_api(label + "-first") as client:
        _, root = login(client)
        assert client.post("/api/auth/login", json={"email": "tecnico@sistec.com", "password": "Tecnico123!"}).status_code == 401
        technician, _ = login(client, "tecnico@sistec.com", PASSWORD)
        assert technician["nombre"] == "Técnico personalizado"
        _, headers = login(client, tenants["A"]["email"], PASSWORD)
        assert all(row["empresa_id"] == tenants["A"]["company"] for row in json_response(client.get("/api/services/", headers=headers)))
        assert client.get(f"/api/services/{tenants['B']['spare_order']}", headers=headers).status_code == 404
        for company, number in (("A", 12), ("B", 4)):
            invoice = json_response(client.post("/api/invoices/", headers=root, json={
                "servicio_id": tenants[company]["spare_order"], "tipo_comprobante": "BOLETA", "serie": "BOOT"}), 201)
            assert invoice["numero"] == number
    after_use = data_snapshot()
    startup(label + "-second")
    assert data_snapshot() == after_use
    with live_api(label + "-second") as client:
        _, headers = login(client, tenants["A"]["email"], PASSWORD)
        order = json_response(client.post("/api/services/", headers=headers, json={
            "cliente_id": tenants["A"]["client"], "tipo_servicio": "Repair", "descripcion": "After restart", "monto": 50}), 201)
        invoice = json_response(client.post("/api/invoices/", headers=headers, json={
            "servicio_id": order["id"], "tipo_comprobante": "BOLETA", "serie": "BOOT"}), 201)
        assert invoice["numero"] == 13
    evidence("installation-" + label, {"source_revision": revision, "history_preserved": True,
        "second_start_preserved_all_rows_and_counters": True, "A_numbers": [12, 13], "B_numbers": [4]})


@pytest.mark.parametrize("is_called", [False, True])
def test_second_start_does_not_rewind_seed_id_sequences(is_called):
    startup("sequence-initial-" + str(is_called))
    with engine.begin() as connection:
        for table in ("companies", "roles", "users", "licenses"):
            connection.execute(text("SELECT setval(pg_get_serial_sequence(:table,'id'),10000,:called)"), {"table": table, "called": is_called})
    rows = data_snapshot()
    previous = seed_sequence_state()
    startup("sequence-second-" + str(is_called))
    assert seed_sequence_state() == previous
    assert data_snapshot() == rows


def test_restored_explicit_ids_are_preserved_and_new_accounts_get_unused_ids():
    create_bootstrap_schema()
    with SessionLocal() as db:
        db.add_all([Role(id=1, nombre="LEGACY_ROLE"), Role(id=1000, nombre="SUPERADMIN")])
        db.add(Company(id=900, nombre="Restored company", limite_usuarios=10))
        db.flush()
        db.add_all([User(id=1, nombre="Restored one", email="restored-one@example.com", rol_id=1000,
                        empresa_id=None, password_hash=get_password_hash(PASSWORD), activo=True),
                    User(id=1000, nombre="Restored two", email="restored-two@example.com", rol_id=1000,
                        empresa_id=None, password_hash=get_password_hash(PASSWORD), activo=True)])
        db.commit()
    with engine.connect() as connection:
        users = connection.execute(text("SELECT id,nombre,email,password_hash FROM users ORDER BY id")).all()
    startup("restored-explicit-ids")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT id,nombre,email,password_hash FROM users WHERE id IN (1,1000) ORDER BY id")).all() == users
        assert connection.execute(text("SELECT min(id) FROM users WHERE email LIKE '%@sistec.com'")).scalar_one() > 1000
        assert connection.execute(text("SELECT nombre FROM roles WHERE id=1")).scalar_one() == "LEGACY_ROLE"
        assert connection.execute(text("SELECT nombre FROM companies WHERE id=900")).scalar_one() == "Restored company"


def test_partial_schema_is_rejected_without_stamping_or_creating_accounts():
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE partial_installation (id integer primary key)"))
    result = startup("partial-schema", succeeds=False)
    assert "esquema parcial" in result.stderr
    assert set(inspect(engine).get_table_names()) == {"partial_installation"}


def test_unknown_applied_revision_is_rejected_without_restamping():
    create_bootstrap_schema()
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num varchar(32) primary key)"))
        connection.execute(text("INSERT INTO alembic_version VALUES ('unknown_revision')"))
    before = data_snapshot()
    startup("unknown-revision", succeeds=False)
    assert data_snapshot() == before
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "unknown_revision"


def test_unversioned_schema_missing_a_bootstrap_table_is_not_adopted():
    create_bootstrap_schema()
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE payments"))
    before = data_snapshot()
    result = startup("missing-legacy-table", succeeds=False)
    assert "Esquema existente incompleto" in result.stderr
    assert "alembic_version" not in inspect(engine).get_table_names()
    assert data_snapshot() == before


def test_latest_revision_with_missing_table_does_not_complete_startup():
    startup("latest-before-missing-table")
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE payments"))
    before = data_snapshot()
    result = startup("latest-missing-table", succeeds=False)
    assert "faltan tablas: payments" in result.stderr
    assert data_snapshot() == before
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009"


@pytest.mark.parametrize("revision", ["0008", "0009", "unknown_revision"])
def test_version_marker_without_business_tables_is_not_overwritten(revision):
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num varchar(32) primary key)"))
        connection.execute(text("INSERT INTO alembic_version VALUES (:revision)"), {"revision": revision})
    result = startup("version-only-" + revision, succeeds=False)
    assert "no se reemplazará" in result.stderr
    assert set(inspect(engine).get_table_names()) == {"alembic_version"}
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == revision


def test_no_demo_profile_keeps_existing_bootstrap_account_without_recreating_it():
    overrides = {"SEED_DEMO_DATA": "false", "BOOTSTRAP_SUPERADMIN_EMAIL": "bootstrap@example.com",
                 "BOOTSTRAP_SUPERADMIN_PASSWORD": PASSWORD}
    startup("bootstrap-initial", overrides=overrides)
    before = data_snapshot()
    startup("bootstrap-second", overrides={"SEED_DEMO_DATA": "false"})
    assert data_snapshot() == before
    with live_api("bootstrap") as client:
        account, _ = login(client, "bootstrap@example.com", PASSWORD)
        assert account["rol"] == "SUPERADMIN" and account["empresa_id"] is None
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 1
        assert connection.execute(text("SELECT count(*) FROM companies")).scalar_one() == 0
