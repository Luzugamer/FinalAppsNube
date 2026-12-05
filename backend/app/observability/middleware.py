import logging
import re
from time import perf_counter
from uuid import uuid4

from app.observability.context import actor, request_id
from app.observability.metrics import ACTIVE, DURATION, EXCEPTIONS, REQUESTS

logger = logging.getLogger("sistec.http")
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{7,63}")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}


class ObservabilityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        candidate = next((v.decode("latin1") for k, v in scope["headers"] if k.lower() == b"x-request-id"), "")
        identifier = candidate if ID_PATTERN.fullmatch(candidate) else uuid4().hex
        scope["request_id"] = identifier
        token = request_id.set(identifier)
        actor_token = actor.set({})
        started = perf_counter()
        status = 500
        failed = False
        streaming_handshake = None
        excluded = scope["path"].startswith("/health/") or scope["path"] == "/metrics"
        if not excluded:
            try:
                ACTIVE.inc()
            except Exception:
                pass
            logger.info("request_started", extra={"event": "request_started", "method": scope.get("method") if scope.get("method") in METHODS else "OTHER"})

        async def observe_send(message):
            nonlocal status, streaming_handshake
            if message["type"] == "http.response.start":
                status = message["status"]
                if any(k.lower() == b"content-type" and v.startswith(b"text/event-stream") for k, v in message.get("headers", [])):
                    streaming_handshake = perf_counter() - started
                message["headers"] = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"x-request-id"]
                message["headers"].append((b"x-request-id", identifier.encode()))
                if scope["path"].startswith("/api/auth/"):
                    message["headers"] = [(k, v) for k, v in message["headers"] if k.lower() not in (b"cache-control", b"pragma")]
                    message["headers"].extend([(b"cache-control", b"no-store"), (b"pragma", b"no-cache")])
            await send(message)

        try:
            await self.app(scope, receive, observe_send)
        except Exception as exc:
            failed = True
            scope["telemetry_error_type"] = type(exc).__name__
            raise
        finally:
            route = getattr(scope.get("route"), "path", None) or (
                "/static/*" if scope["path"].startswith("/static/") else "unmatched")
            method = scope.get("method") if scope.get("method") in METHODS else "OTHER"
            duration = perf_counter() - started
            if not excluded:
                try:
                    ACTIVE.dec()
                    REQUESTS.labels(method, route, str(status)).inc()
                    # Long-lived SSE measures connection setup, preserving useful HTTP latency percentiles.
                    DURATION.labels(method, route).observe(duration if streaming_handshake is None else streaming_handshake)
                    if failed:
                        EXCEPTIONS.labels(method, route).inc()
                except Exception:
                    # Telemetry storage must never override a business response.
                    pass
                logger.log(logging.ERROR if failed or status >= 500 else logging.INFO, "http_request", extra={
                    "event": "http_request", "method": method, "route": route,
                    "http_status": status, "duration_ms": round(duration * 1000, 3),
                    "error_type": scope.get("telemetry_error_type")})
            request_id.reset(token)
            actor.reset(actor_token)
