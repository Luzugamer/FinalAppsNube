"""Photographs retain their existing public-link access policy in both stores."""
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, RedirectResponse

from app.services.photos import deliver_photo

router = APIRouter()


@router.api_route("/{empresa_id}/{filename}", methods=["GET", "HEAD"], include_in_schema=False)
def photograph(empresa_id: str, filename: str, request: Request):
    delivery = deliver_photo(f"/static/uploads/{empresa_id}/{filename}", request.method)
    if delivery.redirect:
        # The stable URL stays public; the bucket itself needs no public ACL/policy.
        return RedirectResponse(delivery.location, status_code=307, headers={"Cache-Control": "no-store"})
    return FileResponse(delivery.location)
