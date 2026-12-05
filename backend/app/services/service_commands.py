"""Compatibility entry points for existing internal callers."""
from app.commands.services import create_service, update_service_status

__all__ = ["create_service", "update_service_status"]
