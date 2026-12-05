"""Migrate before serving requests; never stamp an existing database at head."""

from pathlib import Path
import os

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, MetaData, inspect, text

from app.db.session import Base, engine
from app.db.init_db import init_db
import app.models  # Register every mapped table before create_all.

BOOTSTRAP_TABLES = (
    "companies", "roles", "users", "clients", "equipment", "services", "products",
    "inventory_movements", "payments", "notifications", "audit_logs", "service_items",
    "invoices", "invoice_items", "licenses",
)


def create_bootstrap_schema() -> None:
    """Legacy revision 0005 is a model bootstrap; later tables belong to Alembic."""
    metadata = MetaData()
    for name in BOOTSTRAP_TABLES:
        table = Base.metadata.tables[name].to_metadata(metadata)
        # New value checks must be diagnosed and installed by revision 0008.
        for constraint in list(table.constraints):
            if isinstance(constraint, CheckConstraint) and (constraint.name or "").startswith("ck_values_"):
                table.constraints.remove(constraint)
    metadata.create_all(bind=engine)


def initialize_schema() -> None:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    tables = set(inspect(engine).get_table_names())
    fresh = "companies" not in tables
    if fresh:
        if tables - {"alembic_version"}:
            raise RuntimeError("La base de datos contiene un esquema parcial; revise antes de iniciar")
        if "alembic_version" in tables:
            with engine.connect() as connection:
                applied = connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
            if applied:
                raise RuntimeError("Existe un historial aplicado sin sus tablas; no se reemplazará la versión registrada")
        create_bootstrap_schema()
        command.stamp(config, "0005")
    elif "alembic_version" not in tables:
        required = set(BOOTSTRAP_TABLES)
        if not required.issubset(tables):
            raise RuntimeError("Esquema existente incompleto; no se puede registrar la versión inicial")
        command.stamp(config, "0005")
    command.upgrade(config, "head")
    missing = set(Base.metadata.tables) - set(inspect(engine).get_table_names())
    if missing:
        raise RuntimeError("Esquema existente incompleto; faltan tablas: " + ", ".join(sorted(missing)))
    init_db()


def verify_schema() -> None:
    """Serving replicas check readiness without migrating, seeding or repairing data."""
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    tables = set(inspect(engine).get_table_names())
    if not set(Base.metadata.tables).issubset(tables) or "alembic_version" not in tables:
        raise RuntimeError("Esquema incompleto; ejecute el inicializador antes de servir solicitudes")
    with engine.connect() as connection:
        applied = set(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())
    if applied != set(ScriptDirectory.from_config(config).get_heads()):
        raise RuntimeError("Esquema desactualizado; ejecute las migraciones con el inicializador")


def main() -> None:
    from app.core.config import settings
    if settings.APP_ENV == "test":
        from testing.safety import assert_test_database
        assert_test_database(engine, os.getenv("TEST_SUITE", ""))
    # Session-scoped PG lock also serializes independent deployment jobs on RDS.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as lock:
        lock.execute(text("SET lock_timeout = '60s'"))
        lock.execute(text("SELECT pg_advisory_lock(9150472026)"))
        try:
            initialize_schema()
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(9150472026)"))
            lock.execute(text("RESET lock_timeout"))


if __name__ == "__main__":
    main()
