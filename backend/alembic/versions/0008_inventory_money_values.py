"""Validate inventory and financial domains before enforcing row constraints.

Revision ID: 0008
Revises: 0007
"""

import json

from alembic import op

from app.db.value_rules_v1 import RULES, constraint_name, diagnose_values

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    tables = sorted({rule.table for rule in RULES})
    # Keep the diagnostic and activation consistent with concurrent writers.
    op.execute("LOCK TABLE " + ", ".join(tables) + " IN SHARE ROW EXCLUSIVE MODE")
    report = diagnose_values(op.get_bind())
    if not report["compatible"]:
        raise RuntimeError("Datos incompatibles con 0008; no se modificaron registros: " + json.dumps(report, ensure_ascii=False))
    for rule in RULES:
        op.create_check_constraint(constraint_name(rule), rule.table, rule.expression)


def downgrade():
    for rule in reversed(RULES):
        op.drop_constraint(constraint_name(rule), rule.table, type_="check")
