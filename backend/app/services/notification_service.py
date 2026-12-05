from sqlalchemy.orm import Session
from app.models.notification import Notification
from app.schemas.notification import NotificationResponse
from app.db.transactions import transaction
from app.services.audit_service import log_audit

class NotificationService:
    @staticmethod
    def register_internal_notice(
        db: Session, cliente_id: int, servicio_id: int, mensaje: str, usuario_id: int, empresa_id: int
    ) -> NotificationResponse:
        with transaction(db):
            notif = Notification(
                empresa_id=empresa_id,
                cliente_id=cliente_id,
                servicio_id=servicio_id,
                tipo="INTERNA",
                mensaje=mensaje,
                estado="REGISTRADO"
            )
            db.add(notif)
            db.flush()
            log_audit(
                db, usuario_id=usuario_id, empresa_id=empresa_id, accion="NOTIFICACION",
                entidad="Notification", entidad_id=notif.id,
                descripcion=f"Aviso interno registrado para el servicio #{servicio_id}"
            )
            db.flush()
            db.refresh(notif)
            return NotificationResponse.model_validate(notif)
