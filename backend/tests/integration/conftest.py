import pytest
from fastapi.testclient import TestClient

from app.main import app
from testing.baseline import BaselineEnvironment


@pytest.fixture(scope="session")
def baseline_environment():
    with TestClient(app) as client:
        yield BaselineEnvironment(client)


@pytest.fixture
def business_case(baseline_environment, request):
    return baseline_environment.new_case(request.node.nodeid)
