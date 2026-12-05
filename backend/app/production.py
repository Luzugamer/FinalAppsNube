"""Explicit production roles: a separate initializer and read-only schema checks."""
import argparse
import os
import re
import sys
from urllib.parse import urlsplit
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.db.connection import database_connect_args


def validate_configuration():
    if settings.APP_ENV != "production":
        raise RuntimeError("La entrada de producción requiere APP_ENV=production")
    if len(settings.SECRET_KEY) < 32 or settings.SECRET_KEY == "super_secret_jwt_key_sistec_2026":
        raise RuntimeError("Configure una SECRET_KEY propia de al menos 32 caracteres")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", settings.MFA_ENCRYPTION_KEY.get_secret_value()):
        raise RuntimeError("Configure MFA_ENCRYPTION_KEY con 64 caracteres hexadecimales")
    if len(settings.REDIS_PASSWORD.get_secret_value()) < 16:
        raise RuntimeError("Configure una REDIS_PASSWORD de al menos 16 caracteres")
    origin = urlsplit(os.environ.get("PUBLIC_ORIGIN", ""))
    if origin.scheme != "https" or not origin.hostname or origin.username or origin.password or origin.path not in ("", "/") or origin.query or origin.fragment:
        raise RuntimeError("PUBLIC_ORIGIN debe ser el origen HTTPS público del sistema")
    if settings.DB_STARTUP_MODE != "verify":
        raise RuntimeError("Las réplicas de producción deben usar DB_STARTUP_MODE=verify")
    application = make_url(os.environ.get("APPLICATION_DATABASE_URL", settings.DATABASE_URL))
    target = make_url(settings.DATABASE_URL)
    identity = lambda url: (url.get_backend_name(), (url.host or "").lower(), url.port or 5432, url.database)
    if target.get_backend_name() != "postgresql" or identity(application) != identity(target):
        raise RuntimeError("El inicializador y las réplicas deben apuntar al mismo PostgreSQL")
    database_connect_args(settings.DATABASE_URL)
    database_connect_args(os.environ.get("APPLICATION_DATABASE_URL", settings.DATABASE_URL))
    from app.infrastructure.photo_storage import validate_photo_storage_configuration
    validate_photo_storage_configuration()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=("initialize", "serve"))
    args, serving_arguments = parser.parse_known_args()
    validate_configuration()
    if args.role == "initialize":
        if serving_arguments:
            parser.error("El inicializador no admite argumentos de Uvicorn")
        from app.db.startup import main as initialize
        initialize()
    else:
        if any(argument in ("--reload", "--reload-dir") for argument in serving_arguments):
            parser.error("La recarga de código está deshabilitada en producción")
        from app.observability.run import main as serve
        sys.argv = [sys.argv[0], *serving_arguments]
        serve()


if __name__ == "__main__":
    main()
