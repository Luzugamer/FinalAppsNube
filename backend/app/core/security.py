from datetime import datetime, timedelta, timezone
from typing import Optional, Any
from jose import jwt
from passlib.context import CryptContext
from app.core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)

def create_access_token(
    subject: str | Any,
    role: str,
    empresa_id: Optional[int] = None,
    expires_delta: Optional[timedelta] = None,
    auth_version: int = 0,
    mfa_verified: bool = False,
    auth_time: int | None = None,
    proof_kind: str = "pwd",
    password_version: str | None = None,
) -> str:
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode = {
        "exp": expire,
        "sub": str(subject),
        "role": role,
        "empresa_id": empresa_id,
        "token_use": "access",
        "ver": auth_version,
        "mfa": mfa_verified,
        "auth_time": auth_time if auth_time is not None else int(datetime.now(timezone.utc).timestamp()),
        "amr": proof_kind,
    }
    if password_version is not None:
        to_encode["pv"] = password_version
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt
