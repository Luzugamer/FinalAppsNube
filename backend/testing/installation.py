"""Real startup and HTTP processes, restricted to the disposable migration DB."""

from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep

import httpx
from sqlalchemy import inspect, text

from app.db.session import engine
from testing.safety import assert_test_database


def startup(label: str, *, overrides=None, succeeds=True):
    assert_test_database(engine, "migration")
    env = {**os.environ, "SISTEC_ENV_FILE": "", **(overrides or {})}
    result = subprocess.run([sys.executable, "-m", "app.db.startup"], env=env,
        capture_output=True, text=True, timeout=45)
    directory = Path(os.environ["TEST_REPORT_DIR"]) / "installation"
    directory.mkdir(exist_ok=True)
    (directory / (label + "-startup.log")).write_text(result.stdout + result.stderr, encoding="utf-8")
    assert (result.returncode == 0) == succeeds, f"Startup {label}: unexpected exit code {result.returncode}; see installation logs"
    return result


@contextmanager
def live_api(label: str, *, suite="migration", timeout=5, application_name=None, overrides=None):
    assert_test_database(engine, suite)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    directory = Path(os.environ["TEST_REPORT_DIR"]) / ("installation" if suite == "migration" else "acceptance")
    directory.mkdir(exist_ok=True)
    with (directory / (label + "-server.log")).open("w", encoding="utf-8") as log:
        env = {**os.environ, "SISTEC_ENV_FILE": "", **(overrides or {})}
        if application_name is not None:
            env["PGAPPNAME"] = application_name
        process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app",
            "--host", "127.0.0.1", "--port", str(port), "--no-access-log", "--log-level", "warning"],
            stdout=log, stderr=subprocess.STDOUT, env=env)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=timeout, trust_env=False) as client:
                client.test_process_pid = process.pid
                deadline = monotonic() + 15
                while monotonic() < deadline:
                    assert process.poll() is None, "The HTTP process exited before readiness"
                    try:
                        if client.get("/health/ready").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    sleep(0.05)
                else:
                    raise AssertionError("The HTTP process did not become ready")
                assert client.get("/health/live").status_code == 200
                yield client
        finally:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def data_snapshot(previous=None):
    """Hash original columns so legitimate migration backfills can be checked separately."""
    result = {}
    with engine.connect() as connection:
        inspector = inspect(connection)
        tables = previous.keys() if previous is not None else sorted(
            name for name in inspector.get_table_names() if name != "alembic_version")
        for table in tables:
            columns = previous[table]["columns"] if previous is not None else [c["name"] for c in inspector.get_columns(table)]
            quote = connection.dialect.identifier_preparer.quote
            fields = ",".join(quote(column) for column in columns)
            order = ",".join(quote(name) for name in inspector.get_pk_constraint(table)["constrained_columns"])
            row = connection.execute(text("SELECT count(*),md5(coalesce(jsonb_agg(to_jsonb(t) ORDER BY "
                + order + ")::text,'[]')) FROM (SELECT " + fields + " FROM " + quote(table) + ") t")).one()
            result[table] = {"columns": columns, "count": row[0], "hash": row[1]}
    return result


def seed_sequence_state():
    with engine.connect() as connection:
        return {table: dict(connection.execute(text(
            f"SELECT last_value,is_called FROM {table}_id_seq"
        )).mappings().one()) for table in ("companies", "roles", "users", "licenses")}
