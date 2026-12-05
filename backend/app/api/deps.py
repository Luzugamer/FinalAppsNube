from typing import Callable
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from app.core.config import settings
from app.db.session import get_db
from app.models.user import User
from app.observability.context import bind_actor
from app.services.auth_sessions import authenticate_session
from app.services.errors import OperationError

oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"{settings.API_V1_STR}/auth/login")

def get_current_user(db: Session = Depends(get_db), token: str = Depends(oauth2_scheme)) -> User:
    try:
        user, _ = authenticate_session(db, token)
    except OperationError as error:
        raise HTTPException(error.status_code, error.detail,
            headers={"WWW-Authenticate": "Bearer"} if error.status_code == 401 else None) from error
    bind_actor(user.id, user.empresa_id)
    return user

def require_superadmin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.rol.nombre != "SUPERADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operación permitida únicamente para el SUPERADMIN global"
        )
    return current_user

def require_admin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.rol.nombre not in ["SUPERADMIN", "ADMIN"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operación permitida únicamente para el Administrador"
        )
    return current_user

def check_permission(modulo: str, accion: str) -> Callable:
    def dependency(current_user: User = Depends(get_current_user)) -> User:
        # SUPERADMIN y ADMIN tienen permisos completos por defecto
        if current_user.rol.nombre in ["SUPERADMIN", "ADMIN"]:
            return current_user
        
        # Si el usuario tiene diccionario de permisos configurado
        if current_user.permisos and isinstance(current_user.permisos, dict):
            mod_perms = current_user.permisos.get(modulo)
            if isinstance(mod_perms, dict) and mod_perms.get(accion) is True:
                return current_user
        
        # Si no tiene permiso explícito granuradizado, bloqueamos acceso
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"No tienes permiso de '{accion}' en el módulo '{modulo}'"
        )
    return dependency
