"""Per-user MFA; PostgreSQL serializes all replay-sensitive state changes."""
import hmac
import re
import secrets
import time

import pyotp

from app.core.config import settings
from app.core.security import verify_password
from app.db.transactions import transaction
from app.models.company import Company
from app.models.user import User
from app.models.user_mfa import UserMfa
from app.observability.context import bind_actor
from app.schemas.mfa import MfaChallenge
from app.services.audit_service import log_audit
from app.services.auth_sessions import token_for_user, valid_session
from app.services.errors import OperationError
from app.services import mfa_challenges as challenges
from app.services.mfa_crypto import cipher, decrypt_secret, encrypt_secret, password_tag, recovery_codes, recovery_hash, totp_step


def now():
    return int(time.time())


def credential(db, user_id, *, lock=False):
    query = db.query(UserMfa).filter(UserMfa.user_id == user_id).populate_existing()
    return (query.with_for_update() if lock else query).first()


def active_user(db, user):
    if user is None or not user.activo:
        raise OperationError(403, "La cuenta no está disponible")
    if user.empresa_id is not None and not db.query(Company.id).filter(
            Company.id == user.empresa_id, Company.activo.is_(True)).first():
        raise OperationError(403, "La empresa se encuentra suspendida o inactiva")
    bind_actor(user.id, user.empresa_id)


def lock_identity(db, user_id):
    user = db.query(User).filter(User.id == user_id).populate_existing().with_for_update().first()
    active_user(db, user)
    return user, credential(db, user_id, lock=True)


def audit(db, user, action, description=None):
    log_audit(db, user.id, action, "User", user.id, description or action.replace("_", " "), empresa_id=user.empresa_id)


def snapshot(user, cred):
    return {"user_id": user.id, "version": cred.auth_version if cred else 0,
        "password_tag": password_tag(user), "company": user.empresa_id, "role": user.rol_id}


def check_snapshot(user, cred, data):
    current = snapshot(user, cred)
    if any(current[key] != data.get(key) for key in current):
        raise OperationError(409, "La cuenta cambió; vuelva a iniciar el proceso")


def recent(claims):
    timestamp = claims.get("auth_time")
    return (claims.get("mfa") is True and type(timestamp) is int
        and 0 <= now() - timestamp <= settings.MFA_RECENT_SECONDS)


def consume_factor(db, user, cred, code, use_recovery, *, status=400):
    if not cred or not cred.enabled:
        raise OperationError(status, "El segundo factor no está activado")
    if use_recovery:
        candidate = recovery_hash(user.id, code)
        match = next((value for value in cred.recovery_hashes if candidate and hmac.compare_digest(candidate, value)), None)
        if match is None:
            raise OperationError(status, "Código inválido, vencido o ya utilizado")
        cred.recovery_hashes = [value for value in cred.recovery_hashes if value != match]
        audit(db, user, "MFA_RECOVERY_USED")
        return "recovery"
    secret = decrypt_secret(user.id, cred.encrypted_secret)
    step = totp_step(secret, code, now(), cred.last_totp_step)
    if step is None:
        raise OperationError(status, "Código inválido, vencido o ya utilizado; espere al siguiente código")
    cred.last_totp_step = step
    return "totp"


def management_proof(db, user, cred, proof):
    claims = db.info.get("access_claims", {})
    if not valid_session(user, cred, claims):
        raise OperationError(401, "La sesión cambió; vuelva a iniciar sesión")
    challenges.rate(user.id, "management", 20)
    if not verify_password(proof.password.get_secret_value(), user.password_hash):
        raise OperationError(400, "La contraseña actual no es correcta")
    if cred and cred.enabled:
        if proof.code and proof.code.get_secret_value():
            challenges.rate(user.id, "factor", 20)
            kind = consume_factor(db, user, cred, proof.code.get_secret_value(), proof.use_recovery)
            return kind, now()
        if not recent(claims):
            raise OperationError(403, "Confirme un código del segundo factor o vuelva a iniciar sesión")
        return claims.get("amr", "totp"), claims["auth_time"]
    return "pwd", now()


def login(db, email, password, *, secure=True):
    with transaction(db):
        user = db.query(User).filter(User.email == email).populate_existing().with_for_update().first()
        cred = credential(db, user.id, lock=True) if user else None
        if cred and cred.enabled:
            challenges.rate(user.id, "password", 20)
        if user is None or not verify_password(password, user.password_hash):
            raise OperationError(401, "Credenciales de acceso incorrectas")
        if not user.activo:
            raise OperationError(400, "Usuario inactivo")
        active_user(db, user)
        if cred and cred.enabled:
            if settings.APP_ENV == "production" and not secure:
                raise OperationError(503, "Utilice HTTPS para acceder con el segundo factor")
            cipher()  # Fail closed if the configured key is missing.
            challenges.rate(user.id, "login_challenge", 10)
            identifier = challenges.create("login", snapshot(user, cred))
            return MfaChallenge(challenge_id=identifier, expires_in=settings.MFA_CHALLENGE_SECONDS)
        audit(db, user, "LOGIN", f"Inicio de sesión exitoso ({user.email})")
        return token_for_user(user, cred)


def status(db, user):
    cred = credential(db, user.id)
    return {"enabled": bool(cred and cred.enabled),
        "available": bool(re.fullmatch(r"[0-9a-fA-F]{64}", settings.MFA_ENCRYPTION_KEY.get_secret_value())),
        "recovery_remaining": len(cred.recovery_hashes) if cred and cred.enabled else 0,
        "recent_verification": recent(db.info.get("access_claims", {})), "period_seconds": 30}


def start_enrollment(db, current_user, proof):
    with transaction(db):
        user, cred = lock_identity(db, current_user.id)
        management_proof(db, user, cred, proof)
        challenges.rate(user.id, "enrollment", 5)
        secret = pyotp.random_base32()
        data = {**snapshot(user, cred), "encrypted_secret": encrypt_secret(user.id, secret)}
        identifier = challenges.create("enrollment", data)
        return {"enrollment_id": identifier, "secret": secret,
            "provisioning_uri": pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="SisTec"),
            "expires_in": settings.MFA_CHALLENGE_SECONDS}


def confirm_enrollment(db, current_user, payload):
    data = challenges.read("enrollment", payload.enrollment_id)
    if data["user_id"] != current_user.id:
        raise OperationError(404, "Enrolamiento no encontrado")
    challenges.rate(current_user.id, "factor", 20)
    claim = secrets.token_hex(16)
    data = challenges.transition("enrollment", payload.enrollment_id, "claim", claim)
    try:
        with transaction(db):
            user, cred = lock_identity(db, current_user.id)
            if not valid_session(user, cred, db.info.get("access_claims", {})):
                raise OperationError(401, "La sesión cambió; vuelva a iniciar sesión")
            check_snapshot(user, cred, data)
            challenges.ensure_current(data)
            secret = decrypt_secret(user.id, data["encrypted_secret"])
            step = totp_step(secret, payload.code.get_secret_value(), now(), -1)
            if step is None:
                raise OperationError(400, "Código inválido o vencido")
            replacing = bool(cred and cred.enabled)
            if cred is None:
                cred = UserMfa(user_id=user.id, auth_version=0)
                db.add(cred)
            codes, hashes = recovery_codes(user.id)
            cred.enabled = True
            cred.encrypted_secret = data["encrypted_secret"]
            cred.last_totp_step = step
            cred.recovery_hashes = hashes
            cred.auth_version += 1
            audit(db, user, "MFA_REPLACED" if replacing else "MFA_ENABLED")
            db.flush()
            challenges.ensure_current(data)
            result = {"enabled": True, "recovery_codes": codes,
                "token": token_for_user(user, cred, proof_kind="totp", auth_time=now())}
    except OperationError as error:
        if error.status_code == 400:
            challenges.transition("enrollment", payload.enrollment_id, "release", claim)
        raise
    challenges.finish("enrollment", payload.enrollment_id, claim)
    return result


def verify_login(db, payload):
    data = challenges.read("login", payload.challenge_id)
    challenges.rate(data["user_id"], "factor", 20)
    claim = secrets.token_hex(16)
    data = challenges.transition("login", payload.challenge_id, "claim", claim)
    try:
        with transaction(db):
            user, cred = lock_identity(db, data["user_id"])
            check_snapshot(user, cred, data)
            challenges.ensure_current(data)
            kind = consume_factor(db, user, cred, payload.code.get_secret_value(), payload.use_recovery, status=401)
            audit(db, user, "LOGIN", "Inicio de sesión con verificación en dos pasos")
            db.flush()
            challenges.ensure_current(data)
            result = token_for_user(user, cred, proof_kind=kind, auth_time=now())
    except OperationError as error:
        if error.status_code == 401:
            challenges.transition("login", payload.challenge_id, "release", claim)
        raise
    challenges.finish("login", payload.challenge_id, claim)
    return result


def manage(db, current_user, proof, action):
    with transaction(db):
        user, cred = lock_identity(db, current_user.id)
        kind, verified_at = management_proof(db, user, cred, proof)
        if cred is None or not cred.enabled:
            raise OperationError(400, "El segundo factor no está activado")
        if action == "disable":
            cred.enabled = False
            cred.encrypted_secret = None
            cred.last_totp_step = -1
            cred.recovery_hashes = []
            codes = []
            event = "MFA_DISABLED"
        else:
            codes, cred.recovery_hashes = recovery_codes(user.id)
            event = "MFA_RECOVERY_REGENERATED"
        cred.auth_version += 1
        audit(db, user, event)
        db.flush()
        return {"enabled": cred.enabled, "recovery_codes": codes,
            "token": token_for_user(user, cred, proof_kind=kind if cred.enabled else "pwd", auth_time=verified_at)}
