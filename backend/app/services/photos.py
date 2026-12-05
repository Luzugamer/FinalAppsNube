"""Stable photo references and storage failures shared by upload and QR flows."""
from dataclasses import dataclass
import re
import uuid

from app.services.errors import OperationError

PHOTO_REFERENCE = re.compile(r"/static/uploads/([1-9][0-9]*)/([0-9a-f]{32}\.(?:jpg|png|webp))")


class PhotoStorageError(Exception):
    def __init__(self, *, safe_to_retry=False, status_code=503):
        self.safe_to_retry = safe_to_retry
        self.status_code = status_code
        self.detail = "No se pudo acceder al almacenamiento de fotografías; inténtelo más tarde"
        super().__init__(self.detail)


@dataclass(frozen=True)
class PhotoDelivery:
    location: str
    redirect: bool = False


def photo_parts(reference: str) -> tuple[int, str]:
    match = PHOTO_REFERENCE.fullmatch(reference)
    if not match:
        raise OperationError(404, "Fotografía no encontrada")
    return int(match[1]), match[2]


def save_photo(contents: bytes, extension: str, empresa_id: int) -> str:
    if extension not in (".jpg", ".png", ".webp") or empresa_id < 1:
        raise OperationError(400, "Fotografía inválida")
    reference = f"/static/uploads/{empresa_id}/{uuid.uuid4().hex}{extension}"
    from app.infrastructure.photo_storage import photo_storage
    photo_storage().save(reference, contents)
    return reference


def delete_photo(reference: str) -> None:
    photo_parts(reference)
    from app.infrastructure.photo_storage import photo_storage
    photo_storage().delete(reference)


def deliver_photo(reference: str, method="GET") -> PhotoDelivery:
    photo_parts(reference)
    from app.infrastructure.photo_storage import photo_storage
    return photo_storage().delivery(reference, method)
