"""Read-only diagnostics for inventory and monetary constraints; stdout is JSON."""

import argparse
import json

from app.db.session import engine
from app.db.value_rules_v1 import diagnose_values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-limit", type=int, default=20, help="Maximum identifiers per rule; 0 exports all")
    args = parser.parse_args()
    if args.sample_limit < 0:
        parser.error("--sample-limit must be >= 0")
    with engine.connect() as connection:
        with connection.begin():
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            report = diagnose_values(connection, args.sample_limit)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["compatible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
