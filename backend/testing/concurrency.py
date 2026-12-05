"""Controlled integration schedules using real requests and PostgreSQL locks.

No business functions or query results are mocked. A temporary external lock
holds writes until two independent requests reach the database, eliminating
reliance on scheduler luck. This is not a throughput or performance test.
"""

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from multiprocessing import get_context
import os
from threading import Barrier, Event, Lock
from time import monotonic
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.db.session import engine, get_db
from app.main import app
from testing.safety import assert_test_database


def _send_in_process(headers, payload, application_name):
    """A separate Python backend process with its own SQLAlchemy pool/session."""
    assert_test_database(engine, "integration")
    worker_engine = create_engine(settings.DATABASE_URL, pool_size=1, max_overflow=0,
        connect_args={"application_name": application_name, "connect_timeout": 5,
                      "options": "-c lock_timeout=15000 -c statement_timeout=20000"})
    worker_session = sessionmaker(bind=worker_engine)
    errors = []

    def database():
        with worker_session() as session:
            yield session

    def record_error(context):
        original = context.original_exception
        diagnostic = getattr(original, "diag", None)
        errors.append({"sqlstate": getattr(original, "pgcode", None),
            "constraint": getattr(diagnostic, "constraint_name", None),
            "table": getattr(diagnostic, "table_name", None)})

    event.listen(worker_engine, "handle_error", record_error)
    app.dependency_overrides[get_db] = database
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.request(payload.get("method", "POST"), payload["path"],
                headers=payload.get("headers", headers), json=payload.get("body"))
            return {"status": response.status_code, "body": response.json()
                    if "application/json" in response.headers.get("content-type", "") else response.text,
                    "backend_pid": os.getpid(), "database_errors": errors}
    finally:
        app.dependency_overrides.pop(get_db, None)
        worker_engine.dispose()
        engine.dispose()


def concurrent_posts(headers, payloads, *, service_id=None, product_id=None, lock_invoices=False, separate_processes=False):
    assert len(payloads) == 2
    assert sum((service_id is not None, product_id is not None, lock_invoices)) == 1
    assert_test_database(engine, "integration")
    application_name = "baseline-race-" + uuid4().hex[:12]
    worker_engine = create_engine(settings.DATABASE_URL, pool_size=2, max_overflow=0,
        connect_args={"application_name": application_name, "connect_timeout": 5,
                      "options": "-c lock_timeout=15000 -c statement_timeout=20000"})
    worker_session = sessionmaker(bind=worker_engine)
    errors = []
    error_lock = Lock()

    def record_error(context):
        original = context.original_exception
        diagnostic = getattr(original, "diag", None)
        with error_lock:
            errors.append({"sqlstate": getattr(original, "pgcode", None),
                "constraint": getattr(diagnostic, "constraint_name", None),
                "table": getattr(diagnostic, "table_name", None)})
    event.listen(worker_engine, "handle_error", record_error)

    def database():
        with worker_session() as session:
            yield session

    previous = app.dependency_overrides.get(get_db)
    if not separate_processes:
        app.dependency_overrides[get_db] = database
    barrier = Barrier(3, timeout=10)

    def send(payload):
        with TestClient(app, raise_server_exceptions=False) as client:
            barrier.wait()
            response = client.request(payload.get("method", "POST"), payload["path"],
                headers=payload.get("headers", headers), json=payload.get("body"))
            return {"status": response.status_code,
                    "body": response.json() if "application/json" in response.headers.get("content-type", "") else response.text}

    gate = engine.connect()
    transaction = gate.begin()
    pool = (ProcessPoolExecutor(max_workers=2, mp_context=get_context("spawn"))
            if separate_processes else ThreadPoolExecutor(max_workers=2))
    waiting = []
    try:
        if lock_invoices:
            gate.execute(text("LOCK TABLE invoices IN SHARE MODE"))
        elif product_id is not None:
            assert gate.execute(text("SELECT id FROM products WHERE id=:id FOR UPDATE"), {"id": product_id}).scalar() == product_id
        else:
            assert gate.execute(text("SELECT id FROM services WHERE id=:id FOR UPDATE"), {"id": service_id}).scalar() == service_id
        if separate_processes:
            futures = [pool.submit(_send_in_process, headers, payload, application_name) for payload in payloads]
        else:
            futures = [pool.submit(send, payload) for payload in payloads]
            barrier.wait()
        deadline = monotonic() + 10
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as monitor:
            while monotonic() < deadline:
                rows = monitor.execute(text("""
                    SELECT pid, wait_event, split_part(ltrim(query), ' ', 1) AS operation
                    FROM pg_stat_activity WHERE datname=current_database()
                    AND application_name=:name AND state='active' AND wait_event_type='Lock'
                """), {"name": application_name}).all()
                if len(rows) == 2:
                    waiting = [{"postgres_pid": row.pid, "wait_event": row.wait_event, "operation": row.operation} for row in rows]
                    break
                Event().wait(0.02)
        assert len(waiting) == 2, "No se estableció la ventana concurrente: esto es un fallo del ensayo, no el defecto esperado"
        transaction.rollback()
        responses = [future.result(timeout=15) for future in futures]
        if separate_processes:
            for response in responses:
                errors.extend(response.pop("database_errors"))
        return {"responses": responses, "database_errors": errors,
                "schedule": {"lock": "invoices SHARE" if lock_invoices else ("product FOR UPDATE" if product_id is not None else "service FOR UPDATE"),
                             "blocked_requests_before_release": waiting}}
    finally:
        if transaction.is_active:
            transaction.rollback()
        gate.close()
        pool.shutdown(wait=True, cancel_futures=True)
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        worker_engine.dispose()
