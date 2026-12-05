"""Immutable stream authorization, revalidated with a short database session."""
from dataclasses import dataclass

from app.db.session import SessionLocal
from app.observability.context import bind_actor
from app.services.auth_sessions import authenticate_session
from app.services.tenancy import query_company


@dataclass(frozen=True)
class LiveAccess:
    user_id: int
    company_id: int | None
    role: str
    topics: frozenset[str]


def authorize(token, empresa_id=None):
    with SessionLocal() as db:
        user, _ = authenticate_session(db, token)
        company = query_company(user, empresa_id)
        bind_actor(user.id, company)
        topics = {"dashboard"}
        for topic, module in (("services", "servicios"), ("payments", "pagos")):
            permissions = user.permisos or {}
            allowed = permissions.get(module, {}) if isinstance(permissions, dict) else {}
            if user.rol.nombre in ("ADMIN", "SUPERADMIN") or (isinstance(allowed, dict) and allowed.get("ver") is True):
                topics.add(topic)
        return LiveAccess(user.id, company, user.rol.nombre, frozenset(topics))
