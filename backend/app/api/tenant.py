"""Compatibility imports; company authorization lives in the application layer."""
from app.services.tenancy import creation_tenant, is_superadmin, require_same_tenant, tenant_query

__all__ = ["creation_tenant", "is_superadmin", "require_same_tenant", "tenant_query"]
