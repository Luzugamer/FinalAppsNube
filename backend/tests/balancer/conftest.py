import os

import httpx
import pytest

from app.db.session import engine
from testing.baseline import BaselineEnvironment
from testing.safety import assert_test_database


@pytest.fixture(scope="session")
def baseline_environment():
    assert_test_database(engine, "integration")
    url = os.environ.get("BALANCER_TEST_URL")
    if url != "http://gateway-balanced:8080":
        raise RuntimeError("Las pruebas de balanceo solo admiten su gateway aislado")
    with httpx.Client(base_url=url, timeout=20, trust_env=False) as client:
        yield BaselineEnvironment(client)


@pytest.fixture
def business_case(baseline_environment, request):
    return baseline_environment.new_case(request.node.nodeid)
