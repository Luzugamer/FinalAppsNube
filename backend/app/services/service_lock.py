"""Shared PostgreSQL lock protocol for mutations of an authorized order."""

from sqlalchemy.orm import Session

from app.services.tenancy import tenant_query
from app.models.service import Service
from app.models.user import User
from app.services.errors import OperationError


def lock_service(db: Session, service_id: int, current_user: User) -> Service:
    query = tenant_query(
        db.query(Service).filter(Service.id == service_id), Service, current_user,
    )
    # Reload even when this Session already holds the order in its identity map.
    service = query.populate_existing().with_for_update(of=Service).first()
    if service is None:
        raise OperationError(404, "Servicio no encontrado")
    # Financial queries must see commits made before we acquired the row lock.
    db.expire(service, ["items", "pagos"])
    return service
