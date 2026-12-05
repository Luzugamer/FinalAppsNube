"""Reject accidental use of development/production databases before any writes."""

import os

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

TARGETS = {
    "integration": ("postgres-test", "siges_test"),
    "migration": ("postgres-migration", "siges_legacy"),
}


def validate_test_target(environment: str, database_url: str, suite: str) -> None:
    if environment != "test" or suite not in TARGETS:
        raise RuntimeError("Se requiere APP_ENV=test y una suite de BD reconocida")
    try:
        url = make_url(database_url)
    except ArgumentError:
        raise RuntimeError("Conexión de pruebas inválida") from None
    host, database = TARGETS[suite]
    if (url.get_backend_name() != "postgresql" or url.host != host
            or url.database != database or url.username != "sistec_test_user"
            or url.port not in (None, 5432) or url.query):
        raise RuntimeError("Conexión rechazada: no es la base aislada de esta suite")


def assert_test_database(engine, suite: str) -> None:
    validate_test_target(os.getenv("APP_ENV", ""), str(engine.url.render_as_string(hide_password=False)), suite)
    with engine.connect() as connection:
        database, username, environment = connection.execute(text(
            "SELECT current_database(), current_user, current_setting('sistec.environment', true)"
        )).one()
    if (database != TARGETS[suite][1] or username != "sistec_test_user"
            or environment != "test"):
        raise RuntimeError("El servidor no confirmó su identidad de pruebas; operación cancelada")
