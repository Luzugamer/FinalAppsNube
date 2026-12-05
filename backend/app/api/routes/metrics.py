import hmac

from fastapi import APIRouter, Header, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST

from app.core.config import settings
from app.observability.metrics import exposition

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
def metrics(authorization: str = Header(default="")):
    secret = settings.METRICS_TOKEN.get_secret_value()
    if not secret:
        raise HTTPException(503, "Métricas no configuradas")
    if not hmac.compare_digest(authorization.encode(), ("Bearer " + secret).encode()):
        raise HTTPException(401, "Acceso de monitorización requerido")
    return Response(content=exposition(), headers={"Content-Type": CONTENT_TYPE_LATEST, "Cache-Control": "no-store"})
