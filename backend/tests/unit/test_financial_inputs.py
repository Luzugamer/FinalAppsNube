from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.payment import PaymentCreate
from app.schemas.service import ServiceCreate, ServiceUpdateStatus
from app.services.financial import money


@pytest.mark.parametrize("value", [-1, float("inf"), float("-inf"), float("nan"), 100000000])
@pytest.mark.parametrize("kind", ["payment", "create_order", "update_order"])
def test_invalid_financial_inputs_are_rejected(value, kind):
    with pytest.raises(ValidationError):
        if kind == "payment":
            PaymentCreate(servicio_id=1, monto=value, metodo_pago="EFECTIVO")
        elif kind == "create_order":
            ServiceCreate(cliente_id=1, tipo_servicio="Test", descripcion="Test", monto=value)
        else:
            ServiceUpdateStatus(estado="EN_PROCESO", monto=value)


@pytest.mark.parametrize("value,expected", [(0.1, "0.10"), (0.005, "0.01"), (0.004, "0.00")])
def test_money_uses_decimal_half_up_rounding(value, expected):
    assert money(value) == Decimal(expected)
