"""Internal notices require explicit permission and preserve historical rows."""
import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.audit import Audit
from app.models.notification import Notification
from app.models.user import User
from tests.integration.test_transaction_atomicity import snapshot
from testing.baseline import json_response

pytestmark = pytest.mark.integration


def payload(case, company="A", message="Revisión técnica pendiente"):
    return {"servicio_id": case.records[company]["orders"]["payment"]["id"], "mensaje": message}


@pytest.mark.parametrize("role", ["ADMIN", "SUPERADMIN", "TECNICO", "VENDEDOR"])
def test_notice_permission_and_audit_reference(business_case, role):
    case = business_case
    actor = case.environment.superadmin if role == "SUPERADMIN" else case.actor("A", role)
    if role in ("TECNICO", "VENDEDOR"):
        before = snapshot()
        assert case.client.post("/api/notifications/send", headers=actor.headers, json=payload(case)).status_code == 403
        assert snapshot() == before
        with SessionLocal() as db:
            user = db.get(User, actor.id)
            permissions = dict(user.permisos or {})
            user.permisos = {**permissions, "notificaciones": {"crear": True}}
            db.commit()
    try:
        notice = json_response(case.client.post("/api/notifications/send", headers=actor.headers,
            json=payload(case, message="  Revisión técnica pendiente  ")))
        assert notice["estado"] == "REGISTRADO" and notice["tipo"] == "INTERNA"
        assert notice["mensaje"] == "Revisión técnica pendiente"
        with SessionLocal() as db:
            stored = db.get(Notification, notice["id"])
            assert stored.empresa_id == case.environment.tenants["A"].id
            audit = db.scalar(select(Audit).where(Audit.entidad == "Notification", Audit.entidad_id == notice["id"]))
            assert audit and audit.usuario_id == actor.id and audit.empresa_id == stored.empresa_id
            assert "Aviso interno registrado" in audit.descripcion
        if role in ("TECNICO", "VENDEDOR"):
            before = snapshot()
            assert case.client.post("/api/notifications/send", headers=actor.headers, json=payload(case, "B")).status_code == 404
            assert snapshot() == before
    finally:
        if role in ("TECNICO", "VENDEDOR"):
            with SessionLocal() as db:
                db.get(User, actor.id).permisos = permissions
                db.commit()


def test_other_company_missing_order_and_unauthenticated_requests_write_nothing(business_case):
    case = business_case
    before = snapshot()
    assert case.client.post("/api/notifications/send", json=payload(case)).status_code == 401
    assert case.client.post("/api/notifications/send", headers=case.actor("B").headers, json=payload(case)).status_code == 404
    assert case.client.post("/api/notifications/send", headers=case.actor("A").headers,
        json={"servicio_id": 2147483647, "mensaje": "Aviso"}).status_code == 404
    assert snapshot() == before


@pytest.mark.parametrize("message", ["", "   ", "x" * 501])
def test_invalid_message_is_rejected_without_writes(business_case, message):
    case = business_case
    before = snapshot()
    assert case.client.post("/api/notifications/send", headers=case.actor("A").headers,
        json=payload(case, message=message)).status_code == 422
    assert snapshot() == before


def test_existing_sent_record_is_preserved(business_case):
    case = business_case
    with SessionLocal() as db:
        historical = Notification(empresa_id=case.environment.tenants["A"].id,
            cliente_id=case.records["A"]["customer"]["id"], servicio_id=payload(case)["servicio_id"],
            mensaje="Registro histórico", estado="ENVIADO")
        db.add(historical)
        db.commit()
        previous_id = historical.id
    json_response(case.client.post("/api/notifications/send", headers=case.actor("A").headers, json=payload(case)))
    with SessionLocal() as db:
        historical = db.get(Notification, previous_id)
        assert historical.estado == "ENVIADO" and historical.mensaje == "Registro histórico"
