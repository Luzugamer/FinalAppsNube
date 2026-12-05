"""Transactional invoice counters initialized from historical numbers.

Revision ID: 0007
Revises: 0006
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    # Prevent old writers from changing the historical maximum during backfill.
    op.execute("LOCK TABLE invoices IN SHARE ROW EXCLUSIVE MODE")
    op.create_table(
        "invoice_counters",
        sa.Column("empresa_id", sa.Integer(), nullable=False),
        sa.Column("tipo_comprobante", postgresql.ENUM(
            "BOLETA", "FACTURA", "NOTA_VENTA", name="invoicetype", create_type=False,
        ), nullable=False),
        sa.Column("serie", sa.String(10), nullable=False),
        sa.Column("ultimo_numero", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["empresa_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("empresa_id", "tipo_comprobante", "serie"),
        sa.CheckConstraint("ultimo_numero >= 0", name="ck_invoice_counters_nonnegative"),
    )
    connection = op.get_bind()
    maxima = {}
    for row in connection.execute(sa.text("""
        SELECT empresa_id, tipo_comprobante::text AS tipo, serie, max(numero) AS numero
        FROM invoices GROUP BY empresa_id, tipo_comprobante, serie
    """)).mappings():
        # Same normalization as new requests; historical invoice rows stay intact.
        serie = row["serie"].strip().upper()
        if len(serie) > 10:
            raise RuntimeError("Una serie histórica normalizada supera 10 caracteres; revise antes de migrar")
        key = (row["empresa_id"], row["tipo"], serie)
        maxima[key] = max(maxima.get(key, 0), row["numero"])
    if maxima:
        connection.execute(sa.text("""
            INSERT INTO invoice_counters (empresa_id,tipo_comprobante,serie,ultimo_numero)
            VALUES (:empresa,CAST(:tipo AS invoicetype),:serie,:numero)
        """), [{"empresa": key[0], "tipo": key[1], "serie": key[2], "numero": number}
               for key, number in maxima.items()])


def downgrade():
    op.drop_table("invoice_counters")
