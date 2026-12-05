import pytest
from unittest.mock import Mock
from sqlalchemy.engine import make_url

from testing.safety import assert_test_database, validate_test_target

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("suite,url", [
    ("integration", "postgresql://sistec_test_user:password@postgres-test/siges_test"),
    ("migration", "postgresql://sistec_test_user:password@postgres-migration/siges_legacy"),
])
def test_accepts_only_explicit_test_connection(suite, url):
    validate_test_target("test", url, suite)


@pytest.mark.parametrize("environment,url,suite", [
    ("development", "postgresql://sistec_test_user:p@postgres-test/siges_test", "integration"),
    ("production", "postgresql://sistec_test_user:p@postgres-test/siges_test", "integration"),
    ("test", "postgresql://sistec_dev_user:p@postgres-dev/sistec_dev", "integration"),
    ("test", "postgresql://sistec_test_user:p@remote.example.com/siges_test", "integration"),
    ("test", "postgresql://sistec_test_user:p@postgres-test/sistec_dev", "integration"),
    ("test", "postgresql://postgres:p@postgres-test/siges_test", "integration"),
    ("test", "postgresql://sistec_test_user:p@postgres-test:5434/siges_test", "integration"),
    ("test", "postgresql://sistec_test_user:p@postgres-test/siges_test?host=postgres-dev", "integration"),
    ("test", "postgresql://sistec_test_user:p@postgres-test/siges_test", "migration"),
    ("test", "sqlite:///siges_test", "integration"),
    ("test", "", "integration"),
])
def test_rejects_other_environments_and_databases(environment, url, suite):
    with pytest.raises(RuntimeError):
        validate_test_target(environment, url, suite)


def test_development_target_is_rejected_before_opening_connection(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    engine = Mock(url=make_url("postgresql://sistec_dev_user:p@postgres-dev/sistec_dev"))
    with pytest.raises(RuntimeError):
        assert_test_database(engine, "integration")
    engine.connect.assert_not_called()


@pytest.mark.parametrize("identity", [
    ("sistec_dev", "sistec_test_user", "test"),
    ("siges_test", "sistec_dev_user", "test"),
    ("siges_test", "sistec_test_user", None),
])
def test_server_must_confirm_its_test_identity(monkeypatch, identity):
    monkeypatch.setenv("APP_ENV", "test")
    engine = Mock(url=make_url("postgresql://sistec_test_user:p@postgres-test/siges_test"))
    engine.connect.return_value.__enter__ = Mock()
    engine.connect.return_value.__exit__ = Mock(return_value=False)
    engine.connect.return_value.__enter__.return_value.execute.return_value.one.return_value = identity
    with pytest.raises(RuntimeError):
        assert_test_database(engine, "integration")
