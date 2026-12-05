"""Order read models are fully materialized before leaving the query handler."""
from sqlalchemy.orm import Session, joinedload

from app.models.service import Service
from app.models.user import User
from app.schemas.service import ServiceResponse
from app.services.errors import OperationError
from app.services.tenancy import tenant_query


def list_services(db: Session, current_user: User, cliente_id: int | None = None,
                  empresa_id: int | None = None) -> list[ServiceResponse]:
    with db.no_autoflush:
        query = tenant_query(db.query(Service).options(joinedload(Service.items)), Service, current_user, empresa_id)
        if cliente_id:
            query = query.filter(Service.cliente_id == cliente_id)
        return [ServiceResponse.model_validate(row) for row in query.order_by(Service.id.desc()).all()]


def get_service(db: Session, service_id: int, current_user: User) -> ServiceResponse:
    with db.no_autoflush:
        query = db.query(Service).options(joinedload(Service.items)).filter(Service.id == service_id)
        service = tenant_query(query, Service, current_user).first()
        if service is None:
            raise OperationError(404, "Servicio no encontrado o no pertenece a su empresa")
        return ServiceResponse.model_validate(service)
