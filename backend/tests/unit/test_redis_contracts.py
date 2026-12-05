from unittest.mock import Mock

import pytest
from redis.exceptions import ConnectionError

from app.core.redis_client import validate_test_redis_target
from app.services import dashboard_cache
from app.services.upload_sessions import CaptureError, UploadSessions

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("suite", ["integration", "migration"])
def test_only_disposable_redis_is_a_test_target(suite):
    validate_test_redis_target("redis://redis-test:6379/0", suite, "unique-test-run")


@pytest.mark.parametrize("url,suite,identity", [
    ("redis://redis-dev:6379/0", "integration", "run"),
    ("redis://redis:6379/0", "integration", "run"),
    ("redis://remote.example.com/0", "integration", "run"),
    ("redis://redis-test/1", "integration", "run"),
    ("redis://redis-test/0?host=redis-dev", "integration", "run"),
    ("redis://user:password@redis-test/0", "integration", "run"),
    ("redis://redis-test:6380/0", "integration", "run"),
    ("redis://redis-test/0", "unit", "run"),
    ("redis://redis-test/0", "integration", ""),
])
def test_rejects_other_redis_targets(url, suite, identity):
    with pytest.raises(RuntimeError):
        validate_test_redis_target(url, suite, identity)


def test_cache_outage_falls_back_without_changing_result(monkeypatch):
    def unavailable():
        raise ConnectionError("private-address-and-credentials")
    monkeypatch.setattr(dashboard_cache, "get_redis", unavailable)
    load = Mock(return_value={"total_clientes": 7})
    assert dashboard_cache.cached_stats("company-1", load) == {"total_clientes": 7}
    load.assert_called_once_with()
    dashboard_cache.invalidate({1})  # Must not turn a successful SQL commit into failure.


@pytest.mark.parametrize("result,status", [("missing", 404), ("expired", 410), ("used", 409)])
def test_capture_rejections_are_controlled(monkeypatch, result, status):
    client = Mock()
    client.eval.return_value = [result]
    monkeypatch.setattr("app.services.upload_sessions.get_redis", lambda: client)
    with pytest.raises(CaptureError) as error:
        UploadSessions().transition("a" * 32, "claim", "operation")
    assert error.value.status == status


def test_capture_outage_never_uses_local_memory(monkeypatch):
    client = Mock()
    client.eval.side_effect = ConnectionError("secret")
    monkeypatch.setattr("app.services.upload_sessions.get_redis", lambda: client)
    with pytest.raises(CaptureError) as error:
        UploadSessions().transition("a" * 32)
    assert error.value.status == 503 and "secret" not in error.value.message


@pytest.mark.parametrize("token", ["", "../file", "A" * 32, "a" * 1000])
def test_invalid_capabilities_never_reach_redis(token):
    with pytest.raises(CaptureError) as error:
        UploadSessions().key(token)
    assert error.value.status == 404


def test_access_logs_do_not_expose_capture_tokens():
    import logging
    from app.core.capture_logging import RedactCaptureToken
    token = "b" * 32
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 1, '%s - "%s %s HTTP/%s" %s',
        ("client", "POST", f"/api/uploads/session/{token}/upload", "1.1", 200), None)
    assert RedactCaptureToken().filter(record)
    assert token not in record.getMessage() and "[redacted]" in record.getMessage()
