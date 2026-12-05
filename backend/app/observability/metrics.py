"""Bounded metric labels: no tenant, user, raw URL, token or request ID."""
import os
import atexit
from pathlib import Path

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, REGISTRY, generate_latest, multiprocess

REQUESTS = Counter("sistec_http_requests_total", "Completed HTTP requests", ["method", "route", "status"])
DURATION = Histogram("sistec_http_request_duration_seconds", "HTTP response duration", ["method", "route"],
    buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30, 60))
ACTIVE = Gauge("sistec_http_requests_in_progress", "Active HTTP requests", multiprocess_mode="livesum")
EXCEPTIONS = Counter("sistec_http_exceptions_total", "Unhandled request exceptions", ["method", "route"])
LOG_DROPS = Counter("sistec_log_events_dropped_total", "Events retained on stdout but not shipped", ["reason"])
DB_DURATION = Histogram("sistec_db_query_duration_seconds", "Database statement duration", ["operation"],
    buckets=(.001, .005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30))
DB_ERRORS = Counter("sistec_db_query_errors_total", "Database statement errors", ["operation"])


def exposition() -> bytes:
    directory = os.getenv("PROMETHEUS_MULTIPROC_DIR")
    if not directory:
        return generate_latest(REGISTRY)
    # Abruptly killed workers cannot run shutdown hooks. Remove only their live
    # gauges; completed counters/histograms remain until this container restarts.
    for path in Path(directory).glob("gauge_live*_*.db"):
        try:
            pid = int(path.stem.rsplit("_", 1)[1])
            os.kill(pid, 0)
        except ProcessLookupError:
            multiprocess.mark_process_dead(pid, directory)
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry, path=directory)
    return generate_latest(registry)


def worker_stopped():
    if os.getenv("PROMETHEUS_MULTIPROC_DIR") and Path(os.environ["PROMETHEUS_MULTIPROC_DIR"]).is_dir():
        multiprocess.mark_process_dead(os.getpid())


atexit.register(worker_stopped)
