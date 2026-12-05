"""Count actual SQL statements for the REST refreshes used by live screens.

This is a deterministic integration measurement, not a load test. Fixtures and
Redis belong exclusively to the guarded test environment.
"""
from contextlib import contextmanager

import pytest
from sqlalchemy import event

from app.core.config import settings
from app.db.session import engine
from app.services.dashboard_cache import invalidate
from app.services.live_access import authorize
from testing.baseline import evidence

pytestmark = [pytest.mark.integration, pytest.mark.live]


@contextmanager
def statements():
    rows = []
    def count(connection, cursor, statement, parameters, context, executemany):
        rows.append(statement.split(None, 1)[0].upper())
    event.listen(engine, "before_cursor_execute", count)
    try:
        yield rows
    finally:
        event.remove(engine, "before_cursor_execute", count)


def test_measure_sql_cost_of_live_refreshes(business_case):
    case = business_case
    headers = case.actor("A").headers
    service_id = case.records["A"]["orders"]["payment"]["id"]
    results = {}
    invalidate({case.environment.tenants["A"].id})
    paths = ["/api/dashboard/stats", "/api/services/", "/api/payments/", "/api/products/", f"/api/services/{service_id}"]
    for path in paths:
        with statements() as measured:
            response = case.client.get(path, headers=headers)
        assert response.status_code == 200
        assert measured and set(measured) == {"SELECT"}
        results[path] = len(measured)
    with statements() as measured:
        assert case.client.get("/api/dashboard/stats", headers=headers).status_code == 200
    results["dashboard_cache_hit"] = len(measured)
    with statements() as measured:
        access = authorize(case.actor("A").token)
    assert access.company_id == case.environment.tenants["A"].id
    results["sse_authorization_or_revalidation"] = len(measured)
    evidence("live-query-measurement", {"sql_statements": results,
        "fixture_orders_per_company": 2, "heartbeat_seconds": settings.LIVE_HEARTBEAT_SECONDS,
        "scope": "SQL counts include authentication; no concurrent workload or capacity claim"})
