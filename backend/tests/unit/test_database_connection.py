import pytest

from app.core.config import settings
from app.db.connection import database_connect_args

pytestmark = pytest.mark.unit
LOCAL = "postgresql://user:private-password@postgres-test/database"
RDS = "postgresql://user:private-password@database.abc.us-east-1.rds.amazonaws.com/database"


@pytest.fixture(autouse=True)
def connection_settings(monkeypatch):
    monkeypatch.setattr(settings, "DB_SSL_MODE", "")
    monkeypatch.setattr(settings, "DB_SSL_ROOT_CERT_FILE", "")
    monkeypatch.setattr(settings, "DB_CONNECT_TIMEOUT_SECONDS", 5)


def test_local_connection_keeps_its_driver_defaults():
    assert database_connect_args(LOCAL) == {"connect_timeout": 5}


@pytest.mark.parametrize("mode", ["", "disable", "allow", "prefer", "require", "verify-ca"])
def test_rds_rejects_connections_without_full_verification(monkeypatch, mode):
    monkeypatch.setattr(settings, "DB_SSL_MODE", mode)
    with pytest.raises(RuntimeError, match="RDS requiere") as error:
        database_connect_args(RDS)
    assert "private-password" not in str(error.value)


def test_rds_uses_a_mounted_ca_and_full_verification(monkeypatch, tmp_path):
    ca = tmp_path / "ca.pem"
    ca.write_text("test trust file; TLS validity is exercised by the production check")
    monkeypatch.setattr(settings, "DB_SSL_MODE", "verify-full")
    monkeypatch.setattr(settings, "DB_SSL_ROOT_CERT_FILE", str(ca))
    assert database_connect_args(RDS) == {"connect_timeout": 5, "sslmode": "verify-full", "sslrootcert": str(ca)}


@pytest.mark.parametrize("certificate", ["", "/no/such/ca.pem"])
def test_verified_tls_refuses_missing_ca_files(monkeypatch, certificate):
    monkeypatch.setattr(settings, "DB_SSL_MODE", "verify-full")
    monkeypatch.setattr(settings, "DB_SSL_ROOT_CERT_FILE", certificate)
    with pytest.raises(RuntimeError, match="archivo CA"):
        database_connect_args(RDS)


def test_ssl_query_parameters_are_supported_but_explicit_settings_take_precedence(monkeypatch, tmp_path):
    ca = tmp_path / "ca.pem"
    ca.touch()
    monkeypatch.setattr(settings, "DB_SSL_ROOT_CERT_FILE", str(ca))
    assert database_connect_args(RDS + "?sslmode=verify-full")["sslmode"] == "verify-full"
    monkeypatch.setattr(settings, "DB_SSL_MODE", "verify-full")
    assert database_connect_args(RDS + "?sslmode=disable")["sslmode"] == "verify-full"


@pytest.mark.parametrize("parameter", ["host", "hostaddr", "port", "dbname", "user", "password", "service", "servicefile"])
def test_query_parameters_cannot_redirect_migrations_or_bypass_host_verification(parameter):
    with pytest.raises(RuntimeError, match="redefinir el destino"):
        database_connect_args(LOCAL + f"?{parameter}=another-target")


def test_invalid_ssl_modes_fail_before_connecting():
    with pytest.raises(RuntimeError, match="no reconocido"):
        database_connect_args(LOCAL + "?sslmode=invalid")
