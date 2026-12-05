import logging
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.tenant import creation_tenant, require_same_tenant
from app.db.session import get_db
from app.models.user import User
from app.services.upload_sessions import CaptureError, upload_sessions
from app.services.photos import PhotoStorageError, delete_photo, save_photo

router = APIRouter()
MAX_IMAGE_BYTES = 10 * 1024 * 1024
logger = logging.getLogger(__name__)

class SessionResponse(BaseModel):
    session_id: str
    status: str
    photo_url: str | None = None
    created_at: str


def _image_extension(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    raise HTTPException(400, "Solo se admiten imágenes JPEG, PNG o WebP")


async def _read_image(file: UploadFile) -> tuple[bytes, str]:
    contents = await file.read(MAX_IMAGE_BYTES + 1)
    if len(contents) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "La imagen supera el límite de 10 MB")
    return contents, _image_extension(contents)


def _write_image(contents: bytes, extension: str, empresa_id: int) -> str:
    return save_photo(contents, extension, empresa_id)


async def _save_image(file: UploadFile, empresa_id: int) -> str:
    contents, extension = await _read_image(file)
    return await run_in_threadpool(_write_image, contents, extension, empresa_id)


@router.post("/file")
async def upload_file(
    file: UploadFile = File(...),
    empresa_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target = creation_tenant(db, current_user, empresa_id)
    url = await _save_image(file, target)
    return {"url": url, "filename": url.rsplit("/", 1)[-1]}


@router.post("/session/create", response_model=SessionResponse)
def create_upload_session(
    empresa_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    target = creation_tenant(db, current_user, empresa_id)
    return upload_sessions.create(target, current_user.id)


@router.get("/session/{session_id}", response_model=SessionResponse)
def get_upload_session(session_id: str, current_user: User = Depends(get_current_user)):
    session = upload_sessions.transition(session_id)
    require_same_tenant(current_user, session["empresa_id"])
    if current_user.id != session["creator_id"]:
        raise HTTPException(404, "Sesión de captura no encontrada")
    return session


@router.post("/session/{session_id}/upload")
async def upload_session_photo(session_id: str, file: UploadFile = File(...)):
    # Reject missing/used capabilities before reading the multipart body content.
    session = await run_in_threadpool(upload_sessions.transition, session_id)
    if session["status"] != "PENDING":
        raise HTTPException(409, "La sesión está en uso o ya se utilizó; genere otro QR")
    contents, extension = await _read_image(file)
    claim = uuid.uuid4().hex
    session = await run_in_threadpool(upload_sessions.transition, session_id, "claim", claim)
    try:
        url = await run_in_threadpool(_write_image, contents, extension, session["empresa_id"])
    except PhotoStorageError as error:
        if error.safe_to_retry:
            await run_in_threadpool(upload_sessions.transition, session_id, "release", claim)
        raise
    except OSError:
        # Release only after a known local failure; never retry an uncertain claim.
        await run_in_threadpool(upload_sessions.transition, session_id, "release", claim)
        raise HTTPException(507, "No se pudo guardar la fotografía; vuelva a intentarlo") from None
    # A lost acknowledgement may already have completed. Keep its published file;
    # never reopen the capability or delete a possibly visible photograph.
    try:
        await run_in_threadpool(upload_sessions.transition, session_id, "complete", claim, url)
    except CaptureError as error:
        # Only an authoritative expiration/missing response permits cleanup.
        if error.status in (404, 410):
            try:
                await run_in_threadpool(delete_photo, url)
            except PhotoStorageError:
                logger.warning("expired_photo_cleanup_unavailable")
        raise
    return {"status": "COMPLETED", "photo_url": url}
