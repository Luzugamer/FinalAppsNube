"""Order commands preserve one transaction, company ownership and lock order."""
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.numeric_limits import MAX_MONEY
from app.db.transactions import transaction
from app.models.client import Client
from app.models.equipment import Equipment
from app.models.service import Service, ServiceStatus
from app.models.user import User
from app.schemas.service import ServiceCreate, ServiceResponse, ServiceUpdateStatus
from app.services.audit_service import log_audit
from app.services.errors import OperationError
from app.services.financial import calculate_service_totals, money
from app.services.inventory_service import consume_product
from app.services.photo_reference import validate_photo_url
from app.services.service_lock import lock_service
from app.services.tenancy import creation_tenant


def create_service(db: Session, service_in: ServiceCreate, current_user: User) -> ServiceResponse:
    with transaction(db):
        empresa_id = creation_tenant(db, current_user, service_in.empresa_id)

        client_q = db.query(Client).filter(Client.id == service_in.cliente_id, Client.empresa_id == empresa_id)

        client = client_q.first()

        if not client:
            raise OperationError(
                status_code=404,
                detail="El cliente indicado no pertenece a su empresa o no existe",
            )

        if service_in.equipo_id is not None:
            eq_q = db.query(Equipment).filter(
                Equipment.id == service_in.equipo_id,
                Equipment.cliente_id == service_in.cliente_id,
                Equipment.empresa_id == empresa_id,
            )

            equipment = eq_q.first()

            if not equipment:
                raise OperationError(
                    status_code=400,
                    detail="El equipo no existe o no pertenece al cliente seleccionado",
                )

            if equipment and service_in.imagen_url:
                validate_photo_url(service_in.imagen_url, empresa_id, equipment.imagen_url)
                equipment.imagen_url = service_in.imagen_url
        else:
            validate_photo_url(service_in.imagen_url, empresa_id)

        if service_in.usuario_responsable_id is not None:
            responsible = db.query(User).filter(
                User.id == service_in.usuario_responsable_id,
                User.empresa_id == empresa_id,
                User.activo.is_(True),
            ).first()
            if responsible is None:
                raise OperationError(400, "El responsable no pertenece a la empresa")

        service = Service(
            empresa_id=empresa_id,
            cliente_id=service_in.cliente_id,
            equipo_id=service_in.equipo_id,
            tipo_servicio=service_in.tipo_servicio,
            descripcion=service_in.descripcion,
            fecha_estimada=service_in.fecha_estimada,
            usuario_responsable_id=service_in.usuario_responsable_id,
            monto=money(service_in.monto),
            imagen_url=service_in.imagen_url,
        )

        db.add(service)
        db.flush()
        db.refresh(service)

        log_audit(
            db,
            usuario_id=current_user.id,
            empresa_id=empresa_id,
            accion="CREAR_SERVICIO",
            entidad="Service",
            entidad_id=service.id,
            descripcion=f"Orden de servicio creada #{service.id} tipo={service.tipo_servicio}",
        )

        return ServiceResponse.model_validate(service)


def update_service_status(db: Session, service_id: int, status_in: ServiceUpdateStatus, current_user: User) -> ServiceResponse:
    with transaction(db):
        service = lock_service(db, service_id, current_user)
        if "imagen_url" in status_in.model_fields_set:
            validate_photo_url(status_in.imagen_url, service.empresa_id, service.imagen_url)
            service.imagen_url = status_in.imagen_url
        if status_in.monto is not None:
            new_amount = money(status_in.monto)
            totals = calculate_service_totals(service)
            if money(new_amount + totals[1]) > MAX_MONEY:
                raise OperationError(400, "El total de la orden excede el importe máximo permitido")
            if money(new_amount + totals[1]) < totals[3]:
                raise OperationError(400, "El total de la orden no puede ser inferior a lo ya pagado")
            service.monto = new_amount

        service.estado = status_in.estado
        if status_in.diagnostico is not None:
            service.diagnostico = status_in.diagnostico
        if status_in.estado in (ServiceStatus.TERMINADO, ServiceStatus.ENTREGADO):
            service.fecha_finalizacion = datetime.now(timezone.utc)

        db.flush()
        log_audit(
            db, usuario_id=current_user.id, empresa_id=service.empresa_id,
            accion="CAMBIO_ESTADO_SERVICIO", entidad="Service", entidad_id=service.id,
            descripcion=f"Servicio #{service.id} cambió a estado {service.estado}",
        )
        return ServiceResponse.model_validate(service)
