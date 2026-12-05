"""Redis-backed capture capabilities, with atomic claims and bounded lifetimes."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import uuid

from redis.exceptions import RedisError

from app.core.config import settings
from app.core.redis_client import get_redis, namespace


class CaptureError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message


# Use Redis time on every transition. Reading never extends the original TTL.
TRANSITION = """
local raw = redis.call('GET', KEYS[1])
if not raw then return {'missing'} end
local s = cjson.decode(raw)
local now = tonumber(redis.call('TIME')[1])
if now >= s.expires_at then return {'expired'} end
local action = ARGV[1]
if action == 'read' then return {'ok', raw} end
if action == 'claim' then
  if s.status ~= 'PENDING' then return {'used'} end
  s.status = 'UPLOADING'; s.claim = ARGV[2]
elseif action == 'complete' or action == 'release' then
  if s.status ~= 'UPLOADING' or s.claim ~= ARGV[2] then return {'used'} end
  if action == 'complete' then s.status = 'COMPLETED'; s.photo_url = ARGV[3]
  else s.status = 'PENDING' end
  s.claim = nil
end
local result = cjson.encode(s)
redis.call('SET', KEYS[1], result, 'KEEPTTL')
return {'ok', result}
"""


class UploadSessions:
    def key(self, token: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{32}", token):
            raise CaptureError(404, "Sesión de captura no encontrada")
        return f"{namespace()}:qr:{sha256(token.encode()).hexdigest()}"

    def create(self, company: int, creator: int) -> dict:
        token = uuid.uuid4().hex
        try:
            client = get_redis()
            now = int(client.time()[0])
            session = {"session_id": token, "empresa_id": company, "creator_id": creator,
                "status": "PENDING", "photo_url": None,
                "created_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                "expires_at": now + settings.QR_SESSION_SECONDS}
            created = client.set(self.key(token), json.dumps(session), nx=True,
                ex=settings.QR_SESSION_SECONDS + settings.QR_EXPIRED_RETENTION_SECONDS)
            if not created:
                raise CaptureError(503, "No se pudo crear la sesión de captura")
            return session
        except RedisError:
            raise CaptureError(503, "Captura temporalmente no disponible") from None

    def transition(self, token: str, action="read", claim="", url="") -> dict:
        key = self.key(token)
        try:
            result = get_redis().eval(TRANSITION, 1, key, action, claim, url)
        except RedisError:
            raise CaptureError(503, "Captura temporalmente no disponible") from None
        status = result[0]
        if status == "missing":
            raise CaptureError(404, "Sesión de captura no encontrada")
        if status == "expired":
            raise CaptureError(410, "Sesión de captura expirada; genere otro QR")
        if status == "used":
            raise CaptureError(409, "La sesión está en uso o ya se utilizó; genere otro QR")
        return json.loads(result[1])


upload_sessions = UploadSessions()
