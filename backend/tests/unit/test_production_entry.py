from unittest.mock import Mock

import pytest
from pydantic import SecretStr

from app import production

pytestmark = pytest.mark.unit


@pytest.fixture
def configuration(monkeypatch):
    for key, value in {"APP_ENV": "production", "SECRET_KEY": "a" * 64,
        "MFA_ENCRYPTION_KEY": SecretStr("b" * 64), "REDIS_PASSWORD": SecretStr("c" * 32),
        "DB_STARTUP_MODE": "verify"}.items():
        monkeypatch.setattr(production.settings, key, value)
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://sistec.example.com")
    monkeypatch.delenv("APPLICATION_DATABASE_URL", raising=False)


@pytest.mark.parametrize("field,value", [("APP_ENV", "development"), ("SECRET_KEY", "short"),
    ("MFA_ENCRYPTION_KEY", SecretStr("not-a-key")), ("REDIS_PASSWORD", SecretStr("short")),
    ("DB_STARTUP_MODE", "initialize")])
def test_production_rejects_unsafe_configuration(configuration, monkeypatch, field, value):
    monkeypatch.setattr(production.settings, field, value)
    with pytest.raises(RuntimeError): production.validate_configuration()


@pytest.mark.parametrize("origin", ["http://sistec.example.com", "https://user:password@example.com", "https://example.com/api"])
def test_production_requires_a_public_https_origin(configuration, monkeypatch, origin):
    monkeypatch.setenv("PUBLIC_ORIGIN", origin)
    with pytest.raises(RuntimeError): production.validate_configuration()


@pytest.mark.parametrize("role", ["initialize", "serve"])
def test_production_role_does_not_run_the_other_role(configuration, monkeypatch, role):
    from app.db import startup
    from app.observability import run
    initialize, serve = Mock(), Mock()
    monkeypatch.setattr(startup, "main", initialize)
    monkeypatch.setattr(run, "main", serve)
    monkeypatch.setattr(production.sys, "argv", ["production", role])
    production.main()
    assert initialize.call_count == (role == "initialize")
    assert serve.call_count == (role == "serve")


def test_production_cannot_enable_reload(configuration, monkeypatch):
    monkeypatch.setattr(production.sys, "argv", ["production", "serve", "--reload"])
    with pytest.raises(SystemExit): production.main()


def test_migration_account_cannot_point_at_another_database(configuration, monkeypatch):
    monkeypatch.setenv("APPLICATION_DATABASE_URL", "postgresql://user:password@another-host/another-db")
    with pytest.raises(RuntimeError): production.validate_configuration()
