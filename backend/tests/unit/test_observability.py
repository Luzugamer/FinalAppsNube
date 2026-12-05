import json
import logging
from queue import Queue
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import unexpected_error
from app.observability.context import bind_actor
from app.observability.logging import LogShipper, SafeJsonFormatter
from app.observability.middleware import ObservabilityMiddleware
from app.observability.metrics import REQUESTS, exposition

pytestmark = pytest.mark.unit


@pytest.fixture
def events():
    rows = []
    class Capture(logging.Handler):
        def emit(self, record):
            rows.append(json.loads(SafeJsonFormatter().format(record)))
    logger = logging.getLogger("sistec")
    handler = Capture()
    original = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    yield rows
    logger.removeHandler(handler)
    logger.setLevel(original)


@pytest.fixture
def client():
    app = FastAPI()
    app.add_middleware(ObservabilityMiddleware)
    app.add_exception_handler(Exception, unexpected_error)
    @app.get("/items/{item_id}")
    def item(item_id: int):
        bind_actor(9, 3)
        return {"id": item_id}
    @app.get("/boom")
    def boom():
        raise ValueError("sensitive-body-password-and-sql")
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_generated_request_id_matches_start_and_completion_logs(client, events):
    response = client.get("/items/12?password=do-not-log", headers={"Authorization": "Bearer do-not-log"})
    identifier = response.headers["x-request-id"]
    assert len(identifier) == 32
    own = [r for r in events if r["request_id"] == identifier]
    assert [r["event"] for r in own] == ["request_started", "http_request"]
    final = own[-1]
    assert final["route"] == "/items/{item_id}" and final["http_status"] == 200
    assert final["usuario_id"] == 9 and final["empresa_id"] == 3
    assert final["duration_ms"] >= 0
    assert "do-not-log" not in json.dumps(events)


@pytest.mark.parametrize("identifier", ["valid-request-0123", "a" * 64])
def test_valid_caller_request_id_is_preserved(client, identifier):
    assert client.get("/items/1", headers={"X-Request-ID": identifier}).headers["x-request-id"] == identifier


@pytest.mark.parametrize("identifier", ["short", "a" * 65, "unsafe/value", "spaces are invalid"])
def test_invalid_request_id_is_replaced(client, identifier):
    result = client.get("/items/1", headers={"X-Request-ID": identifier}).headers["x-request-id"]
    assert len(result) == 32 and result != identifier


@pytest.mark.parametrize("path,status", [("/items/not-an-int", 422), ("/not-real", 404), ("/boom", 500)])
def test_error_responses_keep_request_id_without_private_details(client, events, path, status):
    response = client.get(path, headers={"X-Request-ID": "error-request-0123"})
    assert response.status_code == status
    assert response.headers["x-request-id"] == "error-request-0123"
    assert events[-1]["http_status"] == status
    assert "sensitive-body-password-and-sql" not in response.text + json.dumps(events)


def test_metrics_use_template_routes_and_count_requests_once(client):
    count = REQUESTS.labels("GET", "/items/{item_id}", "200")._value.get()
    client.get("/items/982734651")
    client.get("/items/982734652")
    assert REQUESTS.labels("GET", "/items/{item_id}", "200")._value.get() == count + 2
    raw = exposition().decode()
    assert "982734651" not in raw and "982734652" not in raw
    assert 'route="/items/{item_id}"' in raw
    assert "request_id=" not in raw and "empresa_id=" not in raw


def test_formatter_drops_arbitrary_fields_arguments_and_exception_messages():
    try:
        raise RuntimeError("sensitive-password")
    except RuntimeError:
        import sys
        record = logging.LogRecord("app.example", logging.ERROR, "example.py", 10,
            "sensitive-email %s", ("sensitive-jwt",), sys.exc_info())
    record.body = {"password": "sensitive-body"}
    raw = SafeJsonFormatter().format(record)
    assert "sensitive" not in raw
    assert json.loads(raw)["error_type"] == "RuntimeError"


def test_full_log_queue_never_blocks_the_application():
    from app.observability.metrics import LOG_DROPS
    shipper = LogShipper.__new__(LogShipper)
    shipper.queue = Queue(maxsize=1)
    before = LOG_DROPS.labels("queue_full")._value.get()
    shipper.submit("first")
    shipper.submit("second")
    assert shipper.queue.qsize() == 1
    assert LOG_DROPS.labels("queue_full")._value.get() == before + 1


def test_metrics_storage_failure_does_not_change_response(client, monkeypatch):
    monkeypatch.setattr(REQUESTS, "labels", Mock(side_effect=OSError("temporary telemetry storage failure")))
    assert client.get("/items/1").status_code == 200
