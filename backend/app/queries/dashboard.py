"""Per-company dashboard projection with the existing disposable Redis cache."""
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.client import Client
from app.models.payment import Payment, PaymentStatus
from app.models.product import Product
from app.models.service import Service, ServiceStatus
from app.models.user import User
from app.schemas.dashboard import DashboardStats
from app.services.dashboard_cache import cached_stats
from app.services.tenancy import query_company, tenant_query


def get_dashboard_stats(db: Session, current_user: User, empresa_id: int | None = None) -> DashboardStats:
    company = query_company(current_user, empresa_id)
    scope = "global" if company is None else f"company-{company}"
    with db.no_autoflush:
        result = cached_stats(scope, lambda: _calculate_stats(db, current_user, empresa_id))
        return DashboardStats.model_validate(result)


def _calculate_stats(db: Session, current_user: User, empresa_id: int | None):
    counts = (
        ("total_clientes", Client, db.query(func.count(Client.id)).filter(Client.activo.is_(True))),
        ("servicios_pendientes", Service, db.query(func.count(Service.id)).filter(Service.estado == ServiceStatus.RECIBIDO)),
        ("servicios_en_proceso", Service, db.query(func.count(Service.id)).filter(Service.estado == ServiceStatus.EN_PROCESO)),
        ("servicios_terminados", Service, db.query(func.count(Service.id)).filter(Service.estado == ServiceStatus.TERMINADO)),
        ("productos_stock_bajo", Product, db.query(func.count(Product.id)).filter(Product.activo.is_(True), Product.stock <= Product.stock_minimo)),
    )
    result = {name: tenant_query(query, model, current_user, empresa_id).scalar() or 0
              for name, model, query in counts}
    today = datetime.now(timezone.utc).date()
    payments = db.query(func.sum(Payment.monto)).filter(func.date(Payment.fecha) == today, Payment.estado == PaymentStatus.PAGADO)
    result["ingresos_hoy"] = float(tenant_query(payments, Payment, current_user, empresa_id).scalar() or 0)
    return result
