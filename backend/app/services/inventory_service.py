"""Complete consumption staging shared by the API and internal callers."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.numeric_limits import MAX_CONSUMPTION_QUANTITY, MAX_MONEY
from app.db.transactions import transaction
from app.models.inventory import InventoryMovement, MovementType
from app.models.product import Product
from app.models.service import Service
from app.models.service_item import ServiceItem
from app.models.user import User
from app.schemas.service import AddProductToService
from app.schemas.service_item import ServiceItemResponse
from app.services.audit_service import log_audit
from app.services.errors import OperationError
from app.services.financial import calculate_service_totals, money
from app.services.service_lock import lock_service


def _stage_consumption(
    db: Session, service: Service, producto_id: int, cantidad: int, usuario_id: int, observacion: str,
):
    """Caller owns the transaction and must already hold the order row lock."""
    if type(cantidad) is not int or not 0 < cantidad <= MAX_CONSUMPTION_QUANTITY:
        raise OperationError(400, "La cantidad debe ser un entero positivo dentro del límite permitido")
    product = db.query(Product).filter(
        Product.id == producto_id, Product.empresa_id == service.empresa_id, Product.activo.is_(True),
    ).populate_existing().with_for_update(of=Product).first()
    if product is None:
        raise OperationError(404, "Producto no encontrado en su inventario")
    if product.stock < cantidad:
        raise OperationError(400, f"Stock insuficiente. Stock actual: {product.stock}")
    price = Decimal(str(product.precio_venta))
    if not price.is_finite() or not 0 <= price <= MAX_MONEY:
        raise OperationError(400, "El producto tiene un precio de venta inválido")
    price = money(price)
    subtotal = money(price * cantidad)
    if subtotal > MAX_MONEY or money(calculate_service_totals(service)[2] + subtotal) > MAX_MONEY:
        raise OperationError(400, "El consumo excede el importe máximo permitido para la orden")

    product.stock -= cantidad
    item = ServiceItem(empresa_id=service.empresa_id, servicio_id=service.id,
        producto_id=product.id, cantidad=cantidad, precio_unitario=price, subtotal=subtotal)
    movement = InventoryMovement(empresa_id=service.empresa_id, producto_id=product.id,
        tipo=MovementType.SALIDA, cantidad=cantidad, servicio_id=service.id,
        usuario_id=usuario_id, observacion=observacion)
    db.add_all([item, movement])
    log_audit(db, usuario_id=usuario_id, empresa_id=service.empresa_id,
        accion="SALIDA_INVENTARIO", entidad="Service", entidad_id=service.id,
        descripcion=f"Producto #{product.id} ({product.nombre}) agregado al servicio #{service.id}. Cantidad: {cantidad}")
    return product, item, movement


def consume_product(db: Session, service_id: int, prod_in: AddProductToService, current_user: User):
    with transaction(db):
        service = lock_service(db, service_id, current_user)
        product, item, _ = _stage_consumption(db, service, prod_in.producto_id,
            prod_in.cantidad, current_user.id, f"Producto utilizado en servicio #{service.id}")
        db.flush()
        return {"message": "Producto agregado y stock descontado con éxito",
                "service_item": ServiceItemResponse.model_validate(item).model_dump(),
                "stock_actual": product.stock}


def discount_inventory_for_service(
    db: Session, producto_id: int, cantidad: int, servicio_id: int, usuario_id: int,
    empresa_id: int, observacion: str = "Consumo en Servicio",
):
    """Stage stock, item, movement and audit; retain caller-owned commit/rollback."""
    user = db.query(User).filter(User.id == usuario_id).first()
    if user is None or (user.empresa_id != empresa_id and user.rol.nombre != "SUPERADMIN"):
        raise OperationError(404, "Servicio o usuario no pertenece a la empresa")
    service = db.query(Service).filter(
        Service.id == servicio_id, Service.empresa_id == empresa_id,
    ).populate_existing().with_for_update(of=Service).first()
    if service is None:
        raise OperationError(404, "Servicio o usuario no pertenece a la empresa")
    db.expire(service, ["items", "pagos"])
    _, _, movement = _stage_consumption(db, service, producto_id, cantidad, usuario_id, observacion)
    return movement
