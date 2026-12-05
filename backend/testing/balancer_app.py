"""Guarded probes used to verify the real proxy, including an ambiguous write."""
import socket

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import check_permission, get_current_user
from app.commands.payments import register_payment
from app.db.session import engine, get_db
from app.main import app
from app.schemas.payment import PaymentCreate
from testing.safety import assert_test_database

assert_test_database(engine, "integration")


@app.get("/__test/context")
def context(request: Request, user=Depends(get_current_user)):
    return {"instance": socket.gethostname(), "scheme": request.scope["scheme"],
        "client": request.client.host, "request_id": request.scope.get("request_id")}


@app.api_route("/__test/commit-and-fail", methods=["POST", "PATCH", "PUT", "DELETE"])
def commit_then_fail(payload: PaymentCreate, db: Session = Depends(get_db), user=Depends(check_permission("pagos", "crear"))):
    payment = register_payment(db, payload, user)
    return JSONResponse(status_code=503, content={"committed_payment_id": payment.id})


@app.get("/__test/transient-read")
def transient_read(request: Request, user=Depends(get_current_user)):
    instance = socket.gethostname()
    if request.headers.get("X-Test-Fail-Instance") == instance:
        return JSONResponse(status_code=503, content={"read_unavailable": True})
    return {"instance": instance}
