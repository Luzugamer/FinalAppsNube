"""Align seed-table IDs after explicit inserts, never rewind an existing sequence."""

from sqlalchemy import text
from sqlalchemy.orm import Session

SEED_TABLES = {"companies", "roles", "users", "licenses"}


def align_seed_sequence(db: Session, table: str) -> None:
    if table not in SEED_TABLES:
        raise ValueError("Not a seed table")
    quote = db.connection().dialect.identifier_preparer.quote
    # Normal inserts take a conflicting table lock before evaluating nextval.
    db.execute(text(f"LOCK TABLE {quote(table)} IN SHARE ROW EXCLUSIVE MODE"))
    sequence = db.execute(text("""
        SELECT pg_get_serial_sequence(:table,'id') AS qualified_name, n.nspname, c.relname
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE c.oid=CAST(pg_get_serial_sequence(:table,'id') AS regclass)
    """), {"table": table}).mappings().one_or_none()
    if sequence is None:
        raise RuntimeError(f"Missing ID sequence for seed table {table}")
    name = quote(sequence["nspname"]) + "." + quote(sequence["relname"])
    last, is_called = db.execute(text(f"SELECT last_value,is_called FROM {name}")).one()
    maximum = db.execute(text(f"SELECT max(id) FROM {quote(table)}")).scalar_one()
    if maximum is not None and (last < maximum or (last == maximum and not is_called)):
        db.execute(text("SELECT setval(CAST(:sequence AS regclass),:maximum,true)"),
                   {"sequence": sequence["qualified_name"], "maximum": maximum})
