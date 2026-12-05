import hmac
import time

from jose import jwt, JWTError
from sqlalchemy.orm import joinedload

from app.core.config import settings
from app.core.security import create_access_token
from app.models.user import User
from app.models.user_mfa import UserMfa
from app.schemas.auth import Token
from app.services.errors import OperationError
from app.services.mfa_crypto import password_tag


def authenticate_session(db, token):
    """Short, eagerly loaded authentication shared by REST and persistent streams."""
    try:
        claims = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id = int(claims["sub"])
        if not 0 < user_id <= 2147483647:
            raise ValueError("Invalid subject")
    except (JWTError, ValueError, TypeError, KeyError):
        raise OperationError(401, "No se pudo validar las credenciales") from None
    row = db.query(User, UserMfa).outerjoin(UserMfa, UserMfa.user_id == User.id).options(
        joinedload(User.rol), joinedload(User.empresa)).filter(User.id == user_id).first()
    if row is None or not valid_session(row[0], row[1], claims):
        raise OperationError(401, "No se pudo validar las credenciales")
    user = row[0]
    if not user.activo:
        raise OperationError(400, "Usuario inactivo")
    if user.empresa_id and user.empresa and not user.empresa.activo:
        raise OperationError(403, "La empresa a la que pertenece se encuentra inactiva o suspendida")
    db.info["access_claims"] = claims
    return user, claims


def valid_session(user, credential, claims):
    version = credential.auth_version if credential else 0
    actual = claims.get("ver", 0)
    if claims.get("token_use", "access") != "access" or type(actual) is not int or actual != version:
        return False
    if credential and credential.enabled and claims.get("mfa") is not True:
        return False
    if "pv" in claims and (not isinstance(claims["pv"], str) or not hmac.compare_digest(claims["pv"], password_tag(user))):
        return False
    return True


def token_for_user(user, credential=None, *, proof_kind="pwd", auth_time=None):
    verified = bool(credential and credential.enabled and proof_kind in ("totp", "recovery"))
    if credential and credential.enabled and not verified:
        raise RuntimeError("An enabled second factor must be verified before issuing access")
    token = create_access_token(user.id, user.rol.nombre, user.empresa_id,
        auth_version=credential.auth_version if credential else 0,
        mfa_verified=verified, proof_kind=proof_kind,
        auth_time=int(time.time()) if auth_time is None else auth_time,
        password_version=password_tag(user))
    return Token(access_token=token, token_type="bearer", user_id=user.id,
        nombre=user.nombre, email=user.email, rol=user.rol.nombre, empresa_id=user.empresa_id,
        empresa_nombre=user.empresa.nombre if user.empresa else "SaaS Global", permisos=user.permisos,
        mfa_verified=verified)
