"""Shared request domains; responses keep their existing JSON number formats."""

from typing import Annotated

from pydantic import BeforeValidator, Field

from app.core.numeric_limits import MAX_CONSUMPTION_QUANTITY, MAX_MONEY, MAX_STOCK


def reject_boolean(value):
    if isinstance(value, bool):
        raise ValueError("Un importe debe ser un número, no un booleano")
    return value


Amount = Annotated[float, BeforeValidator(reject_boolean), Field(le=float(MAX_MONEY), allow_inf_nan=False)]
NonnegativeAmount = Annotated[Amount, Field(ge=0)]
PositiveAmount = Annotated[Amount, Field(gt=0)]
StockQuantity = Annotated[int, Field(ge=0, le=MAX_STOCK, strict=True)]
ConsumptionQuantity = Annotated[int, Field(gt=0, le=MAX_CONSUMPTION_QUANTITY, strict=True)]
