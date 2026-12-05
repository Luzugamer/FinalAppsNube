"""Statement timings without SQL text, identifiers or bind parameters."""
from time import perf_counter
import logging
from sqlalchemy import event

from app.db.session import engine
from app.observability.metrics import DB_DURATION, DB_ERRORS


def operation(statement):
    prefix = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else "OTHER"
    return prefix if prefix in {"SELECT", "INSERT", "UPDATE", "DELETE"} else "OTHER"


@event.listens_for(engine, "before_cursor_execute")
def before(connection, cursor, statement, parameters, context, many):
    context.telemetry_started = perf_counter()


@event.listens_for(engine, "after_cursor_execute")
def after(connection, cursor, statement, parameters, context, many):
    if hasattr(context, "telemetry_started"):
        try:
            DB_DURATION.labels(operation(statement)).observe(perf_counter() - context.telemetry_started)
        except Exception:
            pass


@event.listens_for(engine, "handle_error")
def failed(exception_context):
    statement = exception_context.statement or ""
    try:
        DB_ERRORS.labels(operation(statement)).inc()
    except Exception:
        pass
    logging.getLogger("sistec.database").error("database_error", extra={"event": "database_error",
        "operation": operation(statement), "error_type": type(exception_context.original_exception).__name__})
