"""Reserve a number in the caller's PostgreSQL transaction; never commit here."""

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.invoice import InvoiceType
from app.models.invoice_counter import InvoiceCounter
from app.services.errors import OperationError

MAX_INVOICE_NUMBER = 2147483647


def reserve_invoice_number(db: Session, empresa_id: int, tipo: InvoiceType, serie: str) -> int:
    statement = insert(InvoiceCounter).values(
        empresa_id=empresa_id, tipo_comprobante=tipo, serie=serie, ultimo_numero=1,
    ).on_conflict_do_update(
        index_elements=[InvoiceCounter.empresa_id, InvoiceCounter.tipo_comprobante, InvoiceCounter.serie],
        set_={"ultimo_numero": InvoiceCounter.ultimo_numero + 1},
        where=InvoiceCounter.ultimo_numero < MAX_INVOICE_NUMBER,
    ).returning(InvoiceCounter.ultimo_numero)
    number = db.execute(statement).scalar_one_or_none()
    if number is None:
        raise OperationError(409, "La serie alcanzó su número máximo; utilice otra serie")
    return number
