"""TOTP encryption is account-bound; recovery codes contain 128 random bits."""
import base64
import hashlib
import hmac
import json
import re
import secrets

from cryptography.fernet import Fernet, InvalidToken
import pyotp

from app.core.config import settings
from app.services.errors import OperationError


def cipher():
    key = settings.MFA_ENCRYPTION_KEY.get_secret_value()
    if not re.fullmatch(r"[0-9a-fA-F]{64}", key):
        raise OperationError(503, "El segundo factor no está configurado en el servidor")
    return Fernet(base64.urlsafe_b64encode(bytes.fromhex(key)))


def encrypt_secret(user_id: int, secret: str) -> str:
    return cipher().encrypt(json.dumps({"user_id": user_id, "secret": secret}).encode()).decode()


def decrypt_secret(user_id: int, encrypted: str) -> str:
    try:
        payload = json.loads(cipher().decrypt(encrypted.encode()))
        if payload["user_id"] != user_id:
            raise ValueError("Account mismatch")
        return payload["secret"]
    except (InvalidToken, ValueError, KeyError, TypeError):
        raise OperationError(503, "No se pudo verificar el segundo factor; contacte al operador") from None


def password_tag(user) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"{user.id}:{user.password_hash}".encode(), hashlib.sha256).hexdigest()


def totp_step(secret: str, code: str, timestamp: int, last_step: int) -> int | None:
    if not re.fullmatch(r"[0-9]{6}", code):
        return None
    current = timestamp // 30
    otp = pyotp.TOTP(secret, digits=6, interval=30)
    for step in (current, current - 1, current + 1):
        if step > last_step and step >= 0 and hmac.compare_digest(otp.at(step * 30), code):
            return step
    return None


def recovery_hash(user_id: int, code: str) -> str | None:
    normalized = code.upper().replace("-", "").replace(" ", "").strip()
    if not re.fullmatch(r"[0-9A-F]{32}", normalized):
        return None
    return hashlib.sha256(f"{user_id}:{normalized}".encode()).hexdigest()


def recovery_codes(user_id: int):
    raw = [secrets.token_hex(16).upper() for _ in range(10)]
    codes = ["-".join(code[i:i + 4] for i in range(0, 32, 4)) for code in raw]
    return codes, [recovery_hash(user_id, code) for code in codes]
