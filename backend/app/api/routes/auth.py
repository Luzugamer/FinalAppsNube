from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, Token
from app.schemas.mfa import EnrollmentConfirm, LoginVerification, MfaChallenge, PasswordProof
from app.schemas.user import UserResponse
from app.services import mfa_service
from app.core.config import settings

router = APIRouter()


def require_mfa_transport(request: Request):
    if settings.APP_ENV == "production" and request.scope.get("scheme") != "https":
        raise HTTPException(503, "Utilice HTTPS para configurar o verificar el segundo factor")


@router.post("/login", response_model=Token | MfaChallenge)
def login(login_req: LoginRequest, request: Request, db: Session = Depends(get_db)):
    return mfa_service.login(db, str(login_req.email), login_req.password, secure=request.scope.get("scheme") == "https")


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user


@router.get("/mfa/status")
def mfa_status(request: Request, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    result = mfa_service.status(db, user)
    result["available"] = result["available"] and (settings.APP_ENV != "production" or request.scope.get("scheme") == "https")
    return result


@router.post("/mfa/enrollment/start", dependencies=[Depends(require_mfa_transport)])
def mfa_start(proof: PasswordProof, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return mfa_service.start_enrollment(db, user, proof)


@router.post("/mfa/enrollment/confirm", dependencies=[Depends(require_mfa_transport)])
def mfa_confirm(payload: EnrollmentConfirm, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return mfa_service.confirm_enrollment(db, user, payload)


@router.post("/mfa/verify-login", response_model=Token, dependencies=[Depends(require_mfa_transport)])
def mfa_login(payload: LoginVerification, db: Session = Depends(get_db)):
    return mfa_service.verify_login(db, payload)


@router.post("/mfa/disable", dependencies=[Depends(require_mfa_transport)])
def mfa_disable(proof: PasswordProof, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return mfa_service.manage(db, user, proof, "disable")


@router.post("/mfa/recovery/regenerate", dependencies=[Depends(require_mfa_transport)])
def mfa_regenerate(proof: PasswordProof, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return mfa_service.manage(db, user, proof, "regenerate")
