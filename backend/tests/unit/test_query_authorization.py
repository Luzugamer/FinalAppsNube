"""A cached projection must never bypass the current company authorization."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.queries import dashboard
from app.services.errors import OperationError
from app.services.tenancy import query_company

pytestmark = pytest.mark.unit


def actor(role="ADMIN", company=42):
    return SimpleNamespace(rol=SimpleNamespace(nombre=role), empresa_id=company)


@pytest.mark.parametrize("user,requested,expected", [
    (actor(), None, 42), (actor(), 42, 42),
    (actor("SUPERADMIN", None), None, None), (actor("SUPERADMIN", None), 43, 43),
])
def test_company_scope_distinguishes_global_access_from_an_explicit_target(user, requested, expected):
    assert query_company(user, requested) == expected


@pytest.mark.parametrize("user,requested", [(actor(), 43), (actor(company=None), None)])
def test_unauthorized_scope_is_rejected_before_any_cache_or_database_access(monkeypatch, user, requested):
    cached = Mock(side_effect=AssertionError("A forbidden projection must never reach the cache"))
    monkeypatch.setattr(dashboard, "cached_stats", cached)
    with pytest.raises(OperationError) as error:
        dashboard.get_dashboard_stats(None, user, requested)
    assert error.value.status_code == 403
    cached.assert_not_called()
