"""Shared financial calculations; no persistence or transaction control."""

from decimal import Decimal, ROUND_HALF_UP
from app.models.payment import PaymentStatus
from app.models.service import Service

def money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


def calculate_service_totals(service: Service):
    return summarize_amounts(service.monto,
        sum(money(item.subtotal) for item in (service.items or [])),
        sum(money(payment.monto) for payment in (service.pagos or []) if payment.estado == PaymentStatus.PAGADO))


def summarize_amounts(base_amount, product_total, paid_total):
    """Identical Decimal arithmetic for command entities and query projections."""
    mano_de_obra = money(base_amount)
    total_productos = money(product_total)
    total_servicio = money(mano_de_obra + total_productos)
    total_pagado = money(paid_total)

    saldo_pendiente = money(
        total_servicio - total_pagado
    )

    if saldo_pendiente <= Decimal("0.00"):
        saldo_pendiente = Decimal("0.00")
        estado_financiero = "PAGADO"
    elif total_pagado > Decimal("0.00"):
        estado_financiero = "PARCIAL"
    else:
        estado_financiero = "PENDIENTE"

    return (
        mano_de_obra,
        total_productos,
        total_servicio,
        total_pagado,
        saldo_pendiente,
        estado_financiero,
    )
