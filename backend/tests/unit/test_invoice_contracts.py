from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError

from app.schemas.invoice import InvoiceCreate
from app.services.errors import OperationError
from app.services.invoice_service import invoice_transaction


@pytest.mark.parametrize("series", ["", " ", "\t", "A" * 11, "ß" * 6, None, 123])
def test_series_must_be_valid_after_normalization(series):
    with pytest.raises(ValidationError):
        InvoiceCreate(servicio_id=1, tipo_comprobante="BOLETA", serie=series)


def test_series_is_normalized_before_length_validation():
    assert InvoiceCreate(servicio_id=1, tipo_comprobante="BOLETA", serie="  b001  ").serie == "B001"


@pytest.mark.parametrize("code,constraint,controlled", [
    ("23505", "ix_invoices_servicio_id", True),
    ("23505", "ix_invoices_empresa_tipo_serie_numero", True),
    ("23505", "unrelated_unique_key", False),
    ("23503", "foreign_key_failure", False),
    ("40001", None, True), ("40P01", None, True), ("55P03", None, True),
])
def test_only_known_database_conflicts_become_controlled_responses(code, constraint, controlled):
    original = Exception("Database failure")
    original.pgcode = code
    original.diag = SimpleNamespace(constraint_name=constraint)
    error_type = IntegrityError if code.startswith("23") else OperationalError
    db = Mock()
    db.info = {}
    db.commit.side_effect = error_type("statement", {}, original)
    with pytest.raises(OperationError if controlled else error_type) as failure:
        with invoice_transaction(db):
            pass
    db.rollback.assert_called_once_with()
    assert db.info == {}
    if controlled:
        assert failure.value.status_code == 409
