"""Invoice commands; queries and PDF rendering remain in the API."""

from decimal import Decimal
from contextlib import contextmanager

from sqlalchemy.orm import Session, joinedload
from sqlalchemy.exc import IntegrityError, OperationalError

from app.db.transactions import transaction
from app.core.numeric_limits import MAX_MONEY
from app.api.tenant import tenant_query
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.errors import OperationError
from app.models.client import Client
from app.models.invoice import Invoice, InvoiceItem, InvoiceStatus
from app.models.service import ServiceStatus
from app.schemas.invoice import InvoiceCreate, InvoiceResponse
from app.services.financial import money
from app.services.invoice_numbering import reserve_invoice_number
from app.services.service_lock import lock_service


@contextmanager
def invoice_transaction(db: Session):
    try:
        with transaction(db):
            yield
    except (IntegrityError, OperationalError) as error:
        code = getattr(error.orig, "pgcode", None)
        constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
        if code == "23505" and constraint in {
            "ix_invoices_servicio_id", "ix_invoices_empresa_tipo_serie_numero",
        }:
            raise OperationError(409, "La orden o la numeración ya tiene un comprobante; actualice la consulta") from error
        if code in {"40001", "40P01", "55P03"}:
            raise OperationError(409, "La emisión está en conflicto con otra operación; vuelva a intentarlo") from error
        raise


def create_invoice(db: Session, invoice_in: InvoiceCreate, current_user: User) -> InvoiceResponse:
    with invoice_transaction(db):
        service = lock_service(db, invoice_in.servicio_id, current_user)
        empresa_id = service.empresa_id

        if service.estado == ServiceStatus.CANCELADO:
            raise OperationError(
                status_code=400,
                detail=(
                    "No se puede emitir un comprobante "
                    "para un servicio cancelado"
                ),
            )

        existing_invoice = (
            db.query(Invoice)
            .filter(Invoice.servicio_id == service.id, Invoice.empresa_id == empresa_id)
            .first()
        )

        if existing_invoice:
            raise OperationError(
                status_code=400,
                detail=(
                    f"El servicio #{service.id} ya tiene "
                    f"el comprobante #{existing_invoice.id}"
                ),
            )

        client = (
            db.query(Client)
            .filter(Client.id == service.cliente_id, Client.empresa_id == empresa_id)
            .first()
        )

        if not client:
            raise OperationError(
                status_code=404,
                detail="Cliente no encontrado",
            )

        mano_de_obra = money(service.monto)

        total_productos = money(
            sum(
                money(item.subtotal)
                for item in (service.items or [])
            )
        )

        total = money(
            mano_de_obra + total_productos
        )
        if not total.is_finite() or not 0 <= total <= MAX_MONEY:
            raise OperationError(400, "El importe del comprobante está fuera del límite permitido")

        serie = invoice_in.serie.strip().upper()

        numero = reserve_invoice_number(db, empresa_id, invoice_in.tipo_comprobante, serie)

        cliente_nombre = (
            f"{client.nombres} {client.apellidos}"
        ).strip()

        invoice = Invoice(
            empresa_id=empresa_id,
            servicio_id=service.id,
            cliente_id=client.id,
            usuario_id=current_user.id,
            tipo_comprobante=invoice_in.tipo_comprobante,
            serie=serie,
            numero=numero,
            cliente_nombre=cliente_nombre,
            cliente_documento=client.documento,
            cliente_direccion=client.direccion,
            subtotal=total,
            total=total,
            estado=InvoiceStatus.EMITIDO,
            observaciones=invoice_in.observaciones,
        )

        db.add(invoice)
        db.flush()

        # Mano de obra / servicio
        if mano_de_obra > Decimal("0.00"):
            db.add(
                InvoiceItem(
                    empresa_id=empresa_id,
                    comprobante_id=invoice.id,
                    producto_id=None,
                    concepto=f"Servicio - {service.tipo_servicio}",
                    cantidad=Decimal("1.00"),
                    precio_unitario=mano_de_obra,
                    subtotal=mano_de_obra,
                )
            )

        # Productos utilizados
        for item in service.items or []:
            db.add(
                InvoiceItem(
                    empresa_id=empresa_id,
                    comprobante_id=invoice.id,
                    producto_id=item.producto_id,
                    concepto=f"Producto #{item.producto_id}",
                    cantidad=money(item.cantidad),
                    precio_unitario=money(item.precio_unitario),
                    subtotal=money(item.subtotal),
                )
            )

        log_audit(
            db,
            usuario_id=current_user.id,
            empresa_id=empresa_id,
            accion="EMITIR_COMPROBANTE",
            entidad="Invoice",
            entidad_id=invoice.id,
            descripcion=(
                f"Comprobante {invoice.tipo_comprobante.value} "
                f"{invoice.serie}-{invoice.numero} emitido "
                f"para servicio #{service.id} "
                f"por S/ {total:.2f}"
            ),
        )

        db.flush()
        db.refresh(invoice)

        return InvoiceResponse.model_validate(invoice)


def cancel_invoice(db: Session, invoice_id: int, current_user: User) -> InvoiceResponse:
    with invoice_transaction(db):
        query = db.query(Invoice).options(joinedload(Invoice.detalles)).filter(Invoice.id == invoice_id)
        query = tenant_query(query, Invoice, current_user)

        invoice = query.first()

        if not invoice:
            raise OperationError(
                status_code=404,
                detail="Comprobante no encontrado",
            )

        service = lock_service(db, invoice.servicio_id, current_user)
        invoice = query.filter(
            Invoice.empresa_id == service.empresa_id,
            Invoice.servicio_id == service.id,
        ).populate_existing().first()
        if invoice is None:
            raise OperationError(404, "Comprobante no encontrado")

        if invoice.estado == InvoiceStatus.ANULADO:
            raise OperationError(
                status_code=400,
                detail="El comprobante ya está anulado",
            )

        invoice.estado = InvoiceStatus.ANULADO

        log_audit(
            db,
            usuario_id=current_user.id,
            empresa_id=invoice.empresa_id,
            accion="ANULAR_COMPROBANTE",
            entidad="Invoice",
            entidad_id=invoice.id,
            descripcion=(
                f"Comprobante {invoice.tipo_comprobante.value} "
                f"{invoice.serie}-{invoice.numero} anulado"
            ),
        )

        db.flush()
        db.refresh(invoice)

        return InvoiceResponse.model_validate(invoice)
