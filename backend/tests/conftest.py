"""Direct pytest defaults to unit tests; DB suites require the guarded runner."""

import os
from pathlib import Path
import tempfile

import pytest

# A plain `pytest` invocation is offline and only collects tests/unit.
if "TEST_SUITE" not in os.environ:
    os.environ["TEST_SUITE"] = "unit"
    os.environ["APP_ENV"] = "test"
    os.environ["DATABASE_URL"] = "postgresql://unit:unit@unit-no-database.invalid/siges_unit"
os.environ["SISTEC_ENV_FILE"] = ""

_static_directory = None
if "STATIC_DIR" not in os.environ:
    work = Path(__file__).resolve().parents[3] / "Nueva carpeta" / "tmp" / "pytest"
    work.mkdir(parents=True, exist_ok=True)
    _static_directory = tempfile.TemporaryDirectory(prefix="static-", dir=work)
    os.environ["STATIC_DIR"] = _static_directory.name


def pytest_collection_modifyitems(config, items):
    for item in items:
        suite = Path(str(item.path)).parent.name
        if suite == "balancer" and os.getenv("TEST_SUITE") != "integration":
            raise pytest.UsageError("Ejecute balanceo con scripts/local.ps1 test-balancer")
        if suite in ("integration", "migration"):
            if os.getenv("TEST_SUITE") != suite:
                raise pytest.UsageError("Ejecute las suites de BD con scripts/local.ps1")


@pytest.fixture(scope="session", autouse=True)
def verify_database_before_tests():
    suite = os.getenv("TEST_SUITE")
    if suite in ("integration", "migration"):
        from app.db.session import engine
        from testing.safety import assert_test_database
        assert_test_database(engine, suite)


@pytest.fixture(autouse=True)
def unit_tests_cannot_connect_to_database(monkeypatch):
    if os.getenv("TEST_SUITE") == "unit":
        from app.db.session import engine
        def reject_connection(*args, **kwargs):
            raise AssertionError("Una prueba unitaria no debe conectarse a PostgreSQL")
        monkeypatch.setattr(engine, "connect", reject_connection)


def pytest_sessionfinish(session, exitstatus):
    if _static_directory is not None:
        _static_directory.cleanup()
