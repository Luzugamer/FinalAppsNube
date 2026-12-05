"""Last committed invoice number per tenant, document type and series."""

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import ENUM
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.invoice import InvoiceType


class InvoiceCounter(Base):
    __tablename__ = "invoice_counters"
    __table_args__ = (CheckConstraint("ultimo_numero >= 0", name="ck_invoice_counters_nonnegative"),)

    empresa_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True,
    )
    tipo_comprobante: Mapped[InvoiceType] = mapped_column(
        ENUM(InvoiceType, name="invoicetype", create_type=False), primary_key=True,
    )
    serie: Mapped[str] = mapped_column(String(10), primary_key=True)
    ultimo_numero: Mapped[int] = mapped_column(Integer, nullable=False)
