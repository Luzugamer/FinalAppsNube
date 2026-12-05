import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import oauth2_scheme
from app.core.config import settings
from app.services.errors import OperationError
from app.services.live_access import authorize
from app.services.live_events import merge_notices

router = APIRouter()


def frame(kind, payload):
    return f"event: {kind}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"


async def notices(request, subscription, token, empresa_id):
    hub = request.app.state.live_hub
    try:
        yield frame("ready", {"topics": sorted(subscription.access.topics), "resync": True})
        while True:
            try:
                notice = await asyncio.wait_for(subscription.queue.get(), settings.LIVE_HEARTBEAT_SECONDS)
                if notice is None:
                    break
                await asyncio.sleep(settings.LIVE_COALESCE_SECONDS)
                while not subscription.queue.empty():
                    following = subscription.queue.get_nowait()
                    if following is None:
                        return
                    notice = merge_notices(notice, following)
            except asyncio.TimeoutError:
                notice = None
            try:
                current = await run_in_threadpool(authorize, token, empresa_id)
                if current != subscription.access:
                    raise OperationError(401, "La sesión cambió")
            except OperationError:
                yield frame("session-ended", {})
                break
            except SQLAlchemyError:
                break
            yield frame("invalidate", notice) if notice is not None else ": keepalive\n\n"
    finally:
        hub.unsubscribe(subscription)


@router.get("/stream", response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}})
async def stream_events(request: Request, empresa_id: int | None = None, token: str = Depends(oauth2_scheme)):
    access = await run_in_threadpool(authorize, token, empresa_id)
    subscription = await request.app.state.live_hub.subscribe(access)
    return StreamingResponse(notices(request, subscription, token, empresa_id), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
