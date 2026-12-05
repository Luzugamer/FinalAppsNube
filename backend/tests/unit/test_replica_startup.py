import asyncio
from pathlib import Path
import tempfile
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.core.config import Settings, settings
from app.observability import run
from app.db import startup

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("mode", ["initialize", "verify"])
def test_replica_startup_only_invokes_its_selected_database_role(monkeypatch, mode):
    initialize, verify, execute = Mock(), Mock(), Mock()
    monkeypatch.setattr(settings, "DB_STARTUP_MODE", mode)
    monkeypatch.setattr(startup, "main", initialize)
    monkeypatch.setattr(startup, "verify_schema", verify)
    monkeypatch.setattr(run.os, "execvp", execute)
    with tempfile.TemporaryDirectory(prefix="sistec-replica-", dir="/tmp") as directory:
        monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", directory)
        run.main()
    assert initialize.call_count == (mode == "initialize")
    assert verify.call_count == (mode == "verify")
    execute.assert_called_once()


def test_unready_schema_cannot_start_a_serving_replica(monkeypatch):
    monkeypatch.setattr(settings, "DB_STARTUP_MODE", "verify")
    monkeypatch.setattr(startup, "verify_schema", Mock(side_effect=RuntimeError("pending migration")))
    execute = Mock()
    monkeypatch.setattr(run.os, "execvp", execute)
    with tempfile.TemporaryDirectory(prefix="sistec-unready-", dir="/tmp") as directory:
        monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", directory)
        with pytest.raises(RuntimeError): run.main()
    execute.assert_not_called()


@pytest.mark.parametrize("values", [{"DB_POOL_SIZE": 0}, {"DB_MAX_OVERFLOW": -1}, {"DB_STARTUP_MODE": "repair"}])
def test_invalid_connection_and_startup_settings_are_rejected(values):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


@pytest.mark.parametrize("client,expected", [("172.29.242.2", "https"), ("172.29.242.128", "http")])
def test_only_the_known_proxy_can_supply_the_transport_scheme(client, expected):
    seen = []
    async def app(scope, receive, send): seen.append(scope["scheme"])
    async def scenario():
        middleware = ProxyHeadersMiddleware(app, trusted_hosts=["172.29.242.2"])
        await middleware({"type": "http", "scheme": "http", "client": (client, 1234),
            "headers": [(b"x-forwarded-proto", b"https")]}, None, None)
    asyncio.run(scenario())
    assert seen == [expected]
