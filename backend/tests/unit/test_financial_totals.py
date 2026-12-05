from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services.financial import calculate_service_totals
from app.models.payment import PaymentStatus

pytestmark = pytest.mark.unit


def test_totals_include_consumption_and_ignore_cancelled_payments():
    service = SimpleNamespace(
        monto=Decimal("100.00"),
        items=[SimpleNamespace(subtotal=Decimal("25.50"))],
        pagos=[SimpleNamespace(monto=Decimal("40.00"), estado=PaymentStatus.PAGADO),
               SimpleNamespace(monto=Decimal("80.00"), estado=PaymentStatus.ANULADO)],
    )
    assert calculate_service_totals(service) == (
        Decimal("100.00"), Decimal("25.50"), Decimal("125.50"),
        Decimal("40.00"), Decimal("85.50"), "PARCIAL",
    )


@pytest.mark.parametrize("payments,balance,state", [
    ([], Decimal("100.00"), "PENDIENTE"),
    ([SimpleNamespace(monto=Decimal("100.00"), estado=PaymentStatus.PAGADO)],
     Decimal("0.00"), "PAGADO"),
])
def test_financial_status_for_unpaid_and_fully_paid_orders(payments, balance, state):
    service = SimpleNamespace(monto=Decimal("100.00"), items=[], pagos=payments)
    result = calculate_service_totals(service)
    assert result[4:] == (balance, state)
