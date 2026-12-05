from pydantic import BaseModel, ConfigDict, field_validator
from app.schemas.numeric import NonnegativeAmount, StockQuantity
from typing import Optional
from datetime import datetime

class ProductBase(BaseModel):
    nombre: str
    categoria: str
    codigo: str
    stock: StockQuantity
    stock_minimo: StockQuantity = 2
    precio_compra: NonnegativeAmount
    precio_venta: NonnegativeAmount

class ProductCreate(ProductBase):
    empresa_id: Optional[int] = None

class ProductUpdate(BaseModel):
    nombre: Optional[str] = None
    categoria: Optional[str] = None
    codigo: Optional[str] = None
    stock: Optional[StockQuantity] = None
    stock_minimo: Optional[StockQuantity] = None
    precio_compra: Optional[NonnegativeAmount] = None
    precio_venta: Optional[NonnegativeAmount] = None
    activo: Optional[bool] = None

    @field_validator("stock", "stock_minimo", "precio_compra", "precio_venta", mode="before")
    @classmethod
    def values_cannot_be_cleared(cls, value):
        if value is None:
            raise ValueError("El campo no admite null; omítalo para conservar su valor")
        return value

class ProductResponse(ProductBase):
    id: int
    empresa_id: int
    activo: bool
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)
