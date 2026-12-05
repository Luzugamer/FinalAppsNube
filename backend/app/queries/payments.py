"""Payment DTOs; the order, consumed amount and payments share one SQL snapshot."""
from sqlalchemy import and_, func
from sqlalchemy.orm import Session

from app.models.payment import Payment, PaymentStatus
from app.models.service import Service
from app.models.service_item import ServiceItem
from app.models.user import User
from app.schemas.payment import PaymentFinancialSummary, PaymentListResponse, PaymentResponse
from app.services.errors import OperationError
from app.services.financial import summarize_amounts
from app.services.tenancy import tenant_query


def list_payments(db: Session, current_user: User, empresa_id: int | None = None) -> list[PaymentResponse]:
    with db.no_autoflush:
        query = tenant_query(db.query(Payment), Payment, current_user, empresa_id)
        return [PaymentResponse.model_validate(row) for row in query.order_by(Payment.fecha.desc()).all()]


def get_service_payments(db: Session, servicio_id: int, current_user: User) -> PaymentListResponse:
    with db.no_autoflush:
        consumed = db.query(func.coalesce(func.sum(ServiceItem.subtotal), 0)).filter(
            ServiceItem.servicio_id == Service.id, ServiceItem.empresa_id == Service.empresa_id,
        ).correlate(Service).scalar_subquery()
        query = db.query(Service.id, Service.monto, consumed, Payment).select_from(Service).outerjoin(Payment, and_(
            Payment.servicio_id == Service.id, Payment.empresa_id == Service.empresa_id,
        )).filter(Service.id == servicio_id)
        rows = tenant_query(query, Service, current_user).order_by(Payment.id).all()
        if not rows:
            raise OperationError(404, "Servicio no encontrado")
        payments = [row[3] for row in rows if row[3] is not None]
        paid = sum(payment.monto for payment in payments if payment.estado == PaymentStatus.PAGADO)
        labor, products, total, paid, balance, financial_state = summarize_amounts(rows[0][1], rows[0][2], paid)
        return PaymentListResponse(pagos=[PaymentResponse.model_validate(payment) for payment in payments],
            resumen=PaymentFinancialSummary(servicio_id=servicio_id, mano_de_obra=float(labor),
                total_productos=float(products), total_servicio=float(total), total_pagado=float(paid),
                saldo_pendiente=float(balance), estado_financiero=financial_state))
