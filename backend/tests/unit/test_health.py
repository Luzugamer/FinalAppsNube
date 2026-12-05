from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.routes.health import expected_revisions
from app.db.session import get_db
from app.main import app

pytestmark = pytest.mark.unit


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_liveness_does_not_require_a_database(client):
    assert client.get("/health/live").json() == {"status": "alive"}


def test_readiness_requires_current_schema(client):
    db = Mock()
    db.execute.return_value.scalars.return_value = iter(expected_revisions())
    app.dependency_overrides[get_db] = lambda: db
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_readiness_rejects_old_schema(client):
    db = Mock()
    db.execute.return_value.scalars.return_value = iter(["0005"])
    app.dependency_overrides[get_db] = lambda: db
    assert client.get("/health/ready").status_code == 503


def test_readiness_hides_database_failure_details(client):
    db = Mock()
    db.execute.side_effect = OperationalError("sensitive-host-and-password", {}, Exception())
    app.dependency_overrides[get_db] = lambda: db
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    db.rollback.assert_called_once()
