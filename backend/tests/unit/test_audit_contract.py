from unittest.mock import Mock

from app.services.audit_service import log_audit


def test_audit_only_adds_record_without_confirming_callers_work():
    db = Mock()
    entry = log_audit(db, usuario_id=1, empresa_id=2, accion="TEST", entidad="Service",
                      entidad_id=3, descripcion="Test")
    db.add.assert_called_once_with(entry)
    assert entry.empresa_id == 2 and entry.entidad_id == 3
    db.commit.assert_not_called()
    db.rollback.assert_not_called()
    db.flush.assert_not_called()
