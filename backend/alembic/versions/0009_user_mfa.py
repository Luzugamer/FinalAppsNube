"""Optional per-user TOTP credentials and persistent anti-replay state.

Revision ID: 0009
Revises: 0008
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("user_mfa",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("encrypted_secret", sa.Text(), nullable=True),
        sa.Column("last_totp_step", sa.BigInteger(), nullable=False, server_default=sa.text("-1")),
        sa.Column("auth_version", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("recovery_hashes", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("auth_version >= 0", name="ck_mfa_auth_version"),
        sa.CheckConstraint("jsonb_typeof(recovery_hashes) = 'array'", name="ck_mfa_recovery_array"),
        sa.CheckConstraint("(enabled AND encrypted_secret IS NOT NULL AND last_totp_step >= 0) OR "
            "(NOT enabled AND encrypted_secret IS NULL AND last_totp_step = -1)", name="ck_mfa_secret_state"))


def downgrade():
    op.drop_table("user_mfa")
