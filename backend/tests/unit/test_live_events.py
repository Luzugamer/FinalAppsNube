import asyncio

import pytest

from app.services.live_access import LiveAccess
from app.services.live_events import MAX_IDS, merge_notices
from app.services.live_hub import LiveHub, Subscription

pytestmark = pytest.mark.unit


def test_bursts_are_coalesced_and_large_identifier_lists_request_a_snapshot():
    first = {"topics": ["services"], "service_ids": [1], "company_ids": [8]}
    second = {"topics": ["payments"], "service_ids": [2], "company_ids": [8]}
    assert merge_notices(first, second) == {"topics": ["payments", "services"], "service_ids": [1, 2], "company_ids": [8], "resync": False}
    assert merge_notices(first, {**second, "service_ids": list(range(MAX_IDS + 1))})["resync"]
    bounded = merge_notices(first, {**second, "company_ids": list(range(1, MAX_IDS + 2))})
    assert bounded["resync"] and bounded["company_ids"] == []
    assert merge_notices(bounded, second)["company_ids"] == []


def test_slow_consumers_keep_one_merged_notice_and_disconnect_is_not_overwritten():
    subscription = Subscription(LiveAccess(1, 8, "ADMIN", frozenset({"services"})))
    for identifier in range(20):
        subscription.put({"topics": ["services"], "service_ids": [identifier], "company_ids": [8]})
    assert subscription.queue.qsize() == 1
    assert len(subscription.queue.get_nowait()["service_ids"]) == 20
    subscription.put(None)
    subscription.put({"topics": ["services"]})
    assert subscription.queue.get_nowait() is None


def test_fanout_respects_company_and_module_permissions_without_sending_entity_data():
    hub = LiveHub()
    a = Subscription(LiveAccess(1, 8, "ADMIN", frozenset({"dashboard", "services", "payments"})))
    b = Subscription(LiveAccess(2, 9, "ADMIN", a.access.topics))
    root = Subscription(LiveAccess(3, None, "SUPERADMIN", a.access.topics))
    dashboard_only = Subscription(LiveAccess(4, 8, "TECNICO", frozenset({"dashboard"})))
    for subscriber in (a, b, root, dashboard_only):
        hub.by_company[subscriber.access.company_id].add(subscriber)
    hub.dispatch({"changes": [{"company_id": 8, "topics": ["dashboard", "payments"], "service_ids": [7]}]})
    assert b.queue.empty()
    assert a.queue.get_nowait()["service_ids"] == [7]
    assert root.queue.get_nowait()["company_ids"] == [8]
    assert dashboard_only.queue.get_nowait() == {"topics": ["dashboard"], "company_ids": [8], "service_ids": [], "resync": False}
