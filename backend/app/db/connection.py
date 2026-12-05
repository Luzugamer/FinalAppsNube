"""Connection policy shared by SQLAlchemy sessions and Alembic migrations."""
from pathlib import Path

from sqlalchemy.engine import make_url

from app.core.config import settings


def database_connect_args(database_url: str) -> dict:
    url = make_url(database_url)
    if set(url.query) & {"host", "hostaddr", "port", "dbname", "user", "password", "service", "servicefile"}:
        raise RuntimeError("La URL PostgreSQL no admite redefinir el destino mediante parámetros")
    options = {"connect_timeout": settings.DB_CONNECT_TIMEOUT_SECONDS}
    mode = settings.DB_SSL_MODE or url.query.get("sslmode", "")
    certificate = settings.DB_SSL_ROOT_CERT_FILE or url.query.get("sslrootcert", "")
    if mode not in ("", "disable", "allow", "prefer", "require", "verify-ca", "verify-full"):
        raise RuntimeError("Modo TLS PostgreSQL no reconocido")
    host = (url.host or "").lower().rstrip(".")
    is_rds = host.endswith((".rds.amazonaws.com", ".rds.amazonaws.com.cn"))
    if is_rds and mode != "verify-full":
        raise RuntimeError("RDS requiere DB_SSL_MODE=verify-full y su certificado CA")
    if mode in ("verify-ca", "verify-full"):
        if not certificate or not Path(certificate).is_file():
            raise RuntimeError("Configure un archivo CA accesible en DB_SSL_ROOT_CERT_FILE")
    if mode:
        options["sslmode"] = mode
    if certificate:
        options["sslrootcert"] = certificate
    return options
