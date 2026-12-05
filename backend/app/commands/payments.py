"""Payment commands own their business transaction and audit record."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.db.transactions import transaction
from app.services.tenancy import tenant_query
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.errors import OperationError
from app.models.payment import Payment, PaymentStatus
from app.schemas.payment import PaymentCreate, PaymentResponse
from app.services.financial import money, calculate_service_totals
from app.services.service_lock import lock_service

def register_payment(db: Session, payment_in: PaymentCreate, current_user: User) -> PaymentResponse:
    with transaction(db):
        service = lock_service(db, payment_in.servicio_id, current_user)

        if service.estado.value in ["CANCELADO"]:
            raise OperationError(
                status_code=400,
                detail="No se pueden registrar pagos de un servicio cancelado",
            )

        saldo_pendiente = calculate_service_totals(service)[4]

        monto_pago = money(payment_in.monto)

        if monto_pago <= Decimal("0.00"):
            raise OperationError(
                status_code=400,
                detail="El monto del pago debe ser mayor que cero",
            )

        if monto_pago > saldo_pendiente:
            raise OperationError(
                status_code=400,
                detail=(
                    f"El pago excede el saldo pendiente. "
                    f"Saldo disponible: S/ {saldo_pendiente:.2f}"
                ),
            )

        payment = Payment(
            empresa_id=service.empresa_id,
            servicio_id=service.id,
            monto=monto_pago,
            metodo_pago=payment_in.metodo_pago,
            estado=PaymentStatus.PAGADO,
            usuario_id=current_user.id,
        )

        db.add(payment)
        db.flush()
        db.refresh(payment)

        log_audit(
            db,
            usuario_id=current_user.id,
            empresa_id=service.empresa_id,
            accion="REGISTRAR_PAGO",
            entidad="Payment",
            entidad_id=payment.id,
            descripcion=f"Pago registrado por S/ {monto_pago:.2f} vía {payment.metodo_pago.value} para servicio #{service.id}",
        )

        return PaymentResponse.model_validate(payment)


def cancel_payment(db: Session, payment_id: int, current_user: User) -> PaymentResponse:
    with transaction(db):
        query = db.query(Payment).filter(Payment.id == payment_id)
        query = tenant_query(query, Payment, current_user)

        payment = query.first()

        if not payment:
            raise OperationError(
                status_code=404,
                detail="Pago no encontrado",
            )

        # All payment writers acquire the order first, never a payment row first.
        service = lock_service(db, payment.servicio_id, current_user)
        payment = query.filter(
            Payment.empresa_id == service.empresa_id,
            Payment.servicio_id == service.id,
        ).populate_existing().first()
        if payment is None:
            raise OperationError(404, "Pago no encontrado")

        if payment.estado == PaymentStatus.ANULADO:
            raise OperationError(
                status_code=400,
                detail="El pago ya está anulado",
            )

        payment.estado = PaymentStatus.ANULADO

        db.flush()
        db.refresh(payment)

        log_audit(
            db,
            usuario_id=current_user.id,
            empresa_id=payment.empresa_id,
            accion="ANULAR_PAGO",
            entidad="Payment",
            entidad_id=payment.id,
            descripcion=f"Pago #{payment.id} anulado por S/ {payment.monto:.2f} del servicio #{payment.servicio_id}",
        )

        return PaymentResponse.model_validate(payment)
