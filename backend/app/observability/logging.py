"""Safe JSON stdout and bounded, best-effort HTTP delivery to Logstash."""
import base64
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
from queue import Empty, Full, Queue
import sys
from threading import Event, Thread
import traceback
import urllib.request
from uuid import uuid4

from app.core.config import settings
from app.observability.context import actor, request_id
from app.observability.metrics import LOG_DROPS


class SafeJsonFormatter(logging.Formatter):
    def format(self, record):
        context = actor.get() or {}
        event_id = getattr(record, "telemetry_event_id", None) or uuid4().hex
        record.telemetry_event_id = event_id
        data = {"@timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "service": "sistec-backend", "environment": settings.APP_ENV,
            "event_id": event_id, "level": record.levelname, "logger": record.name,
            "process_id": record.process, "request_id": request_id.get(),
            "instance_id": os.environ.get("HOSTNAME", "local")[:100],
            "usuario_id": context.get("usuario_id"), "empresa_id": context.get("empresa_id"),
            "event": getattr(record, "event", "application_log")}
        # Never serialize arbitrary message arguments, exception messages, bodies,
        # URLs, authorization headers or ORM parameter dictionaries.
        for name in ("method", "route", "http_status", "duration_ms", "error_type", "operation"):
            value = getattr(record, name, None)
            if isinstance(value, (int, float)):
                data[name] = value
            elif isinstance(value, str):
                data[name] = value[:200]
        if record.exc_info and record.exc_info[0]:
            data["error_type"] = record.exc_info[0].__name__
            data["frames"] = [{"file": Path(f.filename).name, "function": f.name, "line": f.lineno}
                for f in traceback.extract_tb(record.exc_info[2])[-8:]]
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


class LogShipper:
    def __init__(self, url, token, capacity=1024, timeout=.5):
        self.url = url
        self.authorization = "Basic " + base64.b64encode(("sistec:" + token).encode()).decode()
        self.queue = Queue(maxsize=capacity)
        self.stop = Event()
        self.timeout = timeout
        self.thread = Thread(target=self.run, name="sistec-log-shipper", daemon=True)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.thread.start()

    def submit(self, message):
        try:
            self.queue.put_nowait(message)
        except Full:
            LOG_DROPS.labels("queue_full").inc()

    def run(self):
        while not self.stop.is_set():
            try:
                message = self.queue.get(timeout=.1)
            except Empty:
                continue
            try:
                req = urllib.request.Request(self.url, data=message.encode(), headers={
                    "Content-Type": "application/json", "Authorization": self.authorization})
                with self.opener.open(req, timeout=self.timeout) as response:
                    response.read(128)
            except Exception:
                LOG_DROPS.labels("sink_unavailable").inc()
            finally:
                self.queue.task_done()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=self.timeout + .2)
        while True:
            try:
                self.queue.get_nowait()
                LOG_DROPS.labels("shutdown").inc()
            except Empty:
                break


class JsonHandler(logging.Handler):
    def __init__(self, shipper=None):
        super().__init__()
        self.shipper = shipper
        self.setFormatter(SafeJsonFormatter())

    def emit(self, record):
        try:
            message = self.format(record)
        except Exception:
            return
        try:
            sys.stdout.write(message + "\n")
            sys.stdout.flush()
        except (OSError, ValueError):
            pass
        if self.shipper:
            try:
                self.shipper.submit(message)
            except Exception:
                pass


_handler = None
_shipper = None
_users = 0


def start_logging():
    global _handler, _shipper, _users
    _users += 1
    if _handler is not None:
        return
    if settings.LOG_INGEST_URL and settings.LOG_INGEST_TOKEN.get_secret_value():
        _shipper = LogShipper(settings.LOG_INGEST_URL, settings.LOG_INGEST_TOKEN.get_secret_value(),
            settings.LOG_QUEUE_SIZE, settings.LOG_INGEST_TIMEOUT_SECONDS)
    _handler = JsonHandler(_shipper)
    for name in ("sistec", "app", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers = [_handler]
        logger.setLevel(logging.INFO)
        logger.propagate = False
    # Each request already has one structured access event with a template route.
    logging.getLogger("uvicorn.access").disabled = True


def stop_logging():
    global _handler, _shipper, _users
    _users = max(0, _users - 1)
    if _users:
        return
    if _shipper:
        _shipper.close()
    for name in ("sistec", "app", "uvicorn.error"):
        logger = logging.getLogger(name)
        if _handler in logger.handlers:
            logger.removeHandler(_handler)
    _handler = _shipper = None
