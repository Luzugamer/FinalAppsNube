"""One bounded synchronous pool per process; async routes offload its I/O."""
from functools import lru_cache
import os
from urllib.parse import urlsplit

from redis import Redis

from app.core.config import settings


def namespace() -> str:
    return f"sistec:{settings.APP_ENV}:{settings.REDIS_NAMESPACE}"


def validate_test_redis_target(url: str, suite: str, identity: str) -> None:
    parsed = urlsplit(url)
    if (suite not in ("integration", "migration") or parsed.scheme != "redis"
            or parsed.hostname != "redis-test" or parsed.port not in (None, 6379)
            or parsed.path != "/0" or parsed.query or parsed.fragment
            or parsed.username or parsed.password or not identity):
        raise RuntimeError("Redis rechazado: se requiere la instancia aislada de pruebas")


@lru_cache(maxsize=4)
def _client(pid: int, url: str, password: str) -> Redis:
    if settings.APP_ENV == "test":
        validate_test_redis_target(url, os.getenv("TEST_SUITE", ""), settings.REDIS_TEST_ID)
    client = Redis.from_url(url, password=password, decode_responses=True,
        socket_timeout=settings.REDIS_TIMEOUT_SECONDS,
        socket_connect_timeout=settings.REDIS_TIMEOUT_SECONDS,
        max_connections=settings.REDIS_MAX_CONNECTIONS, retry_on_timeout=False)
    if settings.APP_ENV == "test" and client.get("sistec:test:identity") != settings.REDIS_TEST_ID:
        client.close()
        raise RuntimeError("El servidor Redis no confirmó su identidad de pruebas")
    return client


def get_redis() -> Redis:
    return _client(os.getpid(), settings.REDIS_URL, settings.REDIS_PASSWORD.get_secret_value())


def close_redis() -> None:
    # No eager connection: offline unit tests never create a Redis client.
    if _client.cache_info().currsize:
        get_redis().close()
    _client.cache_clear()
