from typing import List, Optional

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import check_permission
from app.commands import payments as commands
from app.db.session import get_db
from app.models.user import User
from app.queries import payments as queries
from app.schemas.payment import PaymentCreate, PaymentListResponse, PaymentResponse

router = APIRouter()


@router.get("/", response_model=List[PaymentResponse])
def list_payments(
    empresa_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(check_permission("pagos", "ver")),
):
    return queries.list_payments(db, current_user, empresa_id)


@router.get("/service/{servicio_id}", response_model=PaymentListResponse)
def get_service_payments(
    servicio_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(check_permission("pagos", "ver")),
):
    return queries.get_service_payments(db, servicio_id, current_user)


@router.post("/", response_model=PaymentResponse, status_code=status.HTTP_201_CREATED)
def register_payment(
    payment_in: PaymentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(check_permission("pagos", "crear")),
):
    return commands.register_payment(db, payment_in, current_user)


@router.patch("/{payment_id}/anular", response_model=PaymentResponse)
def cancel_payment(
    payment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(check_permission("pagos", "editar")),
):
    return commands.cancel_payment(db, payment_id, current_user)
