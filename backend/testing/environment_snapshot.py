"""Read-only fingerprints for acceptance of the development environment."""

import json

from sqlalchemy import text

from app.db.session import Base, engine
import app.models


def snapshot() -> dict:
    result = {"data": {}, "sequences": {}}
    with engine.connect() as connection:
        with connection.begin():
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            result["revision"] = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            quote = connection.dialect.identifier_preparer.quote
            for table in Base.metadata.sorted_tables:
                name = quote(table.name)
                order = ",".join(quote(column.name) for column in table.primary_key.columns)
                row = connection.execute(text("SELECT count(*),md5(coalesce(jsonb_agg(to_jsonb(t) ORDER BY "
                    + order + ")::text,'[]')) FROM " + name + " t")).one()
                result["data"][table.name] = {"count": row[0], "hash": row[1]}
                if "id" not in table.c:
                    continue
                sequence = connection.execute(text("""SELECT n.nspname,c.relname FROM pg_class c
                    JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE c.oid=CAST(pg_get_serial_sequence(:table,'id') AS regclass)"""), {"table": table.name}).one_or_none()
                if sequence:
                    qualified = quote(sequence.nspname) + "." + quote(sequence.relname)
                    result["sequences"][table.name] = dict(connection.execute(text(
                        "SELECT last_value,is_called FROM " + qualified)).mappings().one())
    return result


if __name__ == "__main__":
    print(json.dumps(snapshot(), sort_keys=True))
