import pytest
from pydantic import ValidationError

from app.schemas.invoice import InvoiceItemCreate
from app.schemas.payment import PaymentCreate
from app.schemas.product import ProductCreate, ProductUpdate
from app.schemas.service import AddProductToService, ServiceCreate, ServiceUpdateStatus
from app.schemas.service_item import ServiceItemCreate


PRODUCT = {"nombre": "Test", "categoria": "Test", "codigo": "Test", "stock": 1,
           "stock_minimo": 0, "precio_compra": 0, "precio_venta": 1}


@pytest.mark.parametrize("field,value", [
    ("stock", -1), ("stock_minimo", -1), ("stock", 1.5), ("stock", True),
    ("stock", "2"), ("stock", 2147483648), ("precio_compra", -0.01),
    ("precio_venta", -0.01), ("precio_venta", float("nan")),
    ("precio_compra", float("inf")), ("precio_venta", 100000000), ("precio_venta", True),
])
@pytest.mark.parametrize("model", [ProductCreate, ProductUpdate])
def test_product_domains_reject_invalid_stock_and_prices(field, value, model):
    payload = {**PRODUCT, field: value} if model is ProductCreate else {field: value}
    with pytest.raises(ValidationError):
        model(**payload)


@pytest.mark.parametrize("field", ["stock", "stock_minimo", "precio_compra", "precio_venta"])
def test_product_updates_can_omit_but_cannot_clear_required_values(field):
    assert ProductUpdate().model_dump(exclude_unset=True) == {}
    with pytest.raises(ValidationError):
        ProductUpdate(**{field: None})


@pytest.mark.parametrize("quantity", [0, -1, 1.5, True, "2", 100000000])
@pytest.mark.parametrize("model", [AddProductToService, ServiceItemCreate])
def test_consumption_requires_a_positive_integer_that_fits_invoice_quantity(quantity, model):
    with pytest.raises(ValidationError):
        model(producto_id=1, cantidad=quantity)


@pytest.mark.parametrize("field,value", [
    ("cantidad", 0), ("cantidad", -1), ("cantidad", "NaN"),
    ("cantidad", "Infinity"), ("cantidad", "0.001"), ("cantidad", 100000000),
    ("precio_unitario", -1), ("precio_unitario", "NaN"),
    ("precio_unitario", "Infinity"), ("precio_unitario", "0.001"),
])
def test_invoice_line_values_fit_the_persisted_decimal_domain(field, value):
    payload = {"concepto": "Test", "cantidad": 1, "precio_unitario": 1, field: value}
    with pytest.raises(ValidationError):
        InvoiceItemCreate(**payload)


@pytest.mark.parametrize("kind", ["payment", "create_order", "update_order"])
def test_boolean_is_not_a_monetary_amount(kind):
    with pytest.raises(ValidationError):
        if kind == "payment":
            PaymentCreate(servicio_id=1, monto=True, metodo_pago="EFECTIVO")
        elif kind == "create_order":
            ServiceCreate(cliente_id=1, tipo_servicio="Test", descripcion="Test", monto=True)
        else:
            ServiceUpdateStatus(estado="EN_PROCESO", monto=True)


def test_zero_stock_minimum_and_prices_are_valid():
    product = ProductCreate(**{**PRODUCT, "stock": 0, "precio_venta": 0})
    assert product.stock == product.stock_minimo == product.precio_compra == product.precio_venta == 0
