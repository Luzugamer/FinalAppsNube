"""Immutable row rules introduced by revision 0008; version future rules separately."""

from dataclasses import dataclass

from sqlalchemy import CheckConstraint, text


@dataclass(frozen=True)
class ValueRule:
    table: str
    name: str
    expression: str


RULES = (
    ValueRule("products", "stock", "stock >= 0"),
    ValueRule("products", "stock_minimo", "stock_minimo >= 0"),
    ValueRule("products", "precio_compra", "precio_compra BETWEEN 0 AND 99999999.99"),
    ValueRule("products", "precio_venta", "precio_venta BETWEEN 0 AND 99999999.99"),
    ValueRule("inventory_movements", "cantidad", "cantidad > 0"),
    ValueRule("services", "monto", "monto BETWEEN 0 AND 99999999.99"),
    ValueRule("payments", "monto", "monto > 0 AND monto <= 99999999.99"),
    ValueRule("service_items", "cantidad", "cantidad > 0 AND cantidad <= 99999999"),
    ValueRule("service_items", "precio_unitario", "precio_unitario BETWEEN 0 AND 99999999.99"),
    ValueRule("service_items", "subtotal", "subtotal BETWEEN 0 AND 99999999.99"),
    ValueRule("service_items", "calculo", "subtotal = round(precio_unitario * cantidad, 2)"),
    ValueRule("invoices", "subtotal", "subtotal BETWEEN 0 AND 99999999.99"),
    ValueRule("invoices", "total", "total BETWEEN 0 AND 99999999.99"),
    ValueRule("invoice_items", "cantidad", "cantidad > 0 AND cantidad <= 99999999.99"),
    ValueRule("invoice_items", "precio_unitario", "precio_unitario BETWEEN 0 AND 99999999.99"),
    ValueRule("invoice_items", "subtotal", "subtotal BETWEEN 0 AND 99999999.99"),
    ValueRule("invoice_items", "calculo", "subtotal = round(precio_unitario * cantidad, 2)"),
)


def constraint_name(rule: ValueRule) -> str:
    return f"ck_values_{rule.table}_{rule.name}"


def value_constraints(table: str):
    return tuple(CheckConstraint(rule.expression, name=constraint_name(rule)) for rule in RULES if rule.table == table)


def diagnose_values(connection, sample_limit: int = 20) -> dict:
    if sample_limit < 0:
        raise ValueError("sample_limit must be nonnegative; zero means all identifiers")
    violations = []
    for rule in RULES:
        # Names and expressions come exclusively from this immutable ruleset.
        predicate = f"({rule.expression}) IS FALSE"
        count = connection.execute(text(f"SELECT count(*) FROM {rule.table} WHERE {predicate}")).scalar_one()
        if not count:
            continue
        query = f"SELECT id,empresa_id FROM {rule.table} WHERE {predicate} ORDER BY id"
        query += " LIMIT :limit" if sample_limit else ""
        rows = connection.execute(text(query), {"limit": sample_limit}).mappings().all()
        violations.append({"table": rule.table, "rule": constraint_name(rule),
            "condition": rule.expression, "count": count, "records": [dict(row) for row in rows],
            "truncated": len(rows) < count})
    return {"compatible": not violations, "violations": violations}
