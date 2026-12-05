"""Opaque Redis capabilities; claim once across workers, never extend expiry."""
from hashlib import sha256
import json
import logging
import re
import secrets
import time

from redis.exceptions import RedisError

from app.core.config import settings
from app.core.redis_client import get_redis, namespace
from app.services.errors import OperationError

RATE = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return count
"""
TRANSITION = """
local raw = redis.call('GET', KEYS[1])
if not raw then return {'expired'} end
local d = cjson.decode(raw)
if tonumber(redis.call('TIME')[1]) >= d.expires_at then return {'expired'} end
if ARGV[1] == 'claim' then
  if d.state ~= 'PENDING' then return {'used'} end
  if d.attempts >= 5 then return {'limited'} end
  d.attempts = d.attempts + 1; d.state = 'VERIFYING'; d.claim = ARGV[2]
elseif d.state == 'VERIFYING' and d.claim == ARGV[2] then
  if ARGV[1] == 'release' then d.state = 'PENDING' else d.state = 'DONE' end
  d.claim = nil
else return {'used'} end
local result = cjson.encode(d)
redis.call('SET', KEYS[1], result, 'KEEPTTL')
return {'ok', result}
"""


def key(kind, identifier):
    if kind not in ("login", "enrollment") or not re.fullmatch(r"[A-Za-z0-9_-]{43}", identifier):
        raise OperationError(410, "La verificación expiró; vuelva a iniciar el proceso")
    return f"{namespace()}:mfa:{kind}:{sha256(identifier.encode()).hexdigest()}"


def rate(user_id, purpose, maximum=20):
    try:
        count = get_redis().eval(RATE, 1, f"{namespace()}:mfa:rate:{purpose}:{user_id}", settings.MFA_CHALLENGE_SECONDS)
    except RedisError:
        raise OperationError(503, "La verificación temporalmente no está disponible") from None
    if count > maximum:
        raise OperationError(429, "Demasiados intentos; espere cinco minutos antes de volver a intentarlo")


def create(kind, payload):
    identifier = secrets.token_urlsafe(32)
    payload = {**payload, "state": "PENDING", "attempts": 0}
    try:
        client = get_redis()
        payload["expires_at"] = int(client.time()[0]) + settings.MFA_CHALLENGE_SECONDS
        if not client.set(key(kind, identifier), json.dumps(payload), nx=True, ex=settings.MFA_CHALLENGE_SECONDS):
            raise OperationError(503, "No se pudo iniciar la verificación")
    except RedisError:
        raise OperationError(503, "La verificación temporalmente no está disponible") from None
    return identifier


def ensure_current(data):
    if int(time.time()) >= data["expires_at"]:
        raise OperationError(410, "La verificación expiró; vuelva a iniciar el proceso")


def read(kind, identifier):
    try:
        raw = get_redis().get(key(kind, identifier))
    except RedisError:
        raise OperationError(503, "La verificación temporalmente no está disponible") from None
    if raw is None:
        raise OperationError(410, "La verificación expiró; vuelva a iniciar el proceso")
    return json.loads(raw)


def transition(kind, identifier, action, claim):
    try:
        result = get_redis().eval(TRANSITION, 1, key(kind, identifier), action, claim)
    except RedisError:
        raise OperationError(503, "La verificación temporalmente no está disponible") from None
    if result[0] == "expired":
        raise OperationError(410, "La verificación expiró; vuelva a iniciar el proceso")
    if result[0] == "used":
        raise OperationError(409, "La verificación ya está en uso o fue completada")
    if result[0] == "limited":
        raise OperationError(429, "Se agotaron los intentos; vuelva a iniciar el proceso")
    return json.loads(result[1])


def finish(kind, identifier, claim):
    try:
        transition(kind, identifier, "finish", claim)
    except OperationError:
        # The committed credential/counter is authoritative. An uncertain Redis
        # claim stays VERIFYING or disappears; it is never reopened after commit.
        logging.getLogger("sistec.mfa").warning("mfa_finalize_unavailable", extra={"event": "mfa_finalize_unavailable"})
