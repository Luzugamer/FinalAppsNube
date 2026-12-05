"""Company ownership of a photo reference; no file I/O or HTTP dependency."""
import re

from app.services.errors import OperationError


def validate_photo_url(url: str | None, empresa_id: int, existing_url: str | None = None) -> None:
    pattern = rf"/static/uploads/{empresa_id}/[0-9a-f]{{32}}\.(?:jpg|png|webp)"
    if url and url != existing_url and re.fullmatch(pattern, url) is None:
        raise OperationError(400, "La fotografía no pertenece a la empresa")
