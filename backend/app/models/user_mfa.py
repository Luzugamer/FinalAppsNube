from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class UserMfa(Base):
    __tablename__ = "user_mfa"
    __table_args__ = (
        CheckConstraint("auth_version >= 0", name="ck_mfa_auth_version"),
        CheckConstraint("jsonb_typeof(recovery_hashes) = 'array'", name="ck_mfa_recovery_array"),
        CheckConstraint("(enabled AND encrypted_secret IS NOT NULL AND last_totp_step >= 0) OR "
            "(NOT enabled AND encrypted_secret IS NULL AND last_totp_step = -1)", name="ck_mfa_secret_state"),
    )
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    encrypted_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_totp_step: Mapped[int] = mapped_column(BigInteger, nullable=False, default=-1, server_default=text("-1"))
    auth_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))
    recovery_hashes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)
