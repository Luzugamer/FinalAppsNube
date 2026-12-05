from typing import List, Optional

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import check_permission
from app.commands import services as commands
from app.db.session import get_db
from app.models.user import User
from app.queries import services as queries
from app.schemas.service import AddProductToService, ServiceCreate, ServiceResponse, ServiceUpdateStatus

router = APIRouter()


@router.get("/", response_model=List[ServiceResponse])
def get_services(
    cliente_id: Optional[int] = None,
    empresa_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(check_permission("servicios", "ver")),
):
    return queries.list_services(db, current_user, cliente_id, empresa_id)


@router.get("/{service_id}", response_model=ServiceResponse)
def get_service(
    service_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(check_permission("servicios", "ver")),
):
    return queries.get_service(db, service_id, current_user)


@router.post("/", response_model=ServiceResponse, status_code=status.HTTP_201_CREATED)
def create_service(
    service_in: ServiceCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(check_permission("servicios", "crear")),
):
    return commands.create_service(db, service_in, current_user)


@router.patch("/{service_id}/status", response_model=ServiceResponse)
def update_service_status(
    service_id: int,
    status_in: ServiceUpdateStatus,
    db: Session = Depends(get_db),
    current_user: User = Depends(check_permission("servicios", "editar")),
):
    return commands.update_service_status(db, service_id, status_in, current_user)


@router.post("/{service_id}/products")
def add_product_to_service(
    service_id: int,
    prod_in: AddProductToService,
    db: Session = Depends(get_db),
    current_user: User = Depends(check_permission("servicios", "editar")),
):
    return commands.consume_product(db, service_id, prod_in, current_user)
