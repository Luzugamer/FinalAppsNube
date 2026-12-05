"""Disposable per-company aggregates; PostgreSQL remains authoritative."""
from datetime import datetime, timezone
import json
import logging
from time import monotonic
from uuid import uuid4

from redis.exceptions import RedisError
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.redis_client import get_redis, namespace

logger = logging.getLogger(__name__)
PENDING = "dashboard_changed_companies"
TRACKED = {"clients", "services", "products", "payments"}
PUBLISH = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[2], ARGV[2], 'PX', ARGV[3])
return 1
"""


def version_key(scope: str) -> str:
    return f"{namespace()}:dashboard:v1:{scope}:generation"


def invalidate(companies: set[int]) -> None:
    if not companies:
        return
    try:
        client = get_redis()
        with client.pipeline(transaction=True) as pipe:
            for scope in ["global", *(f"company-{c}" for c in sorted(companies))]:
                pipe.set(version_key(scope), uuid4().hex)
            pipe.execute()
    except RedisError:
        # Never turn a committed payment into a reported failure. TTL bounds staleness.
        logger.warning("dashboard_cache_invalidation_unavailable", extra={"event": "cache_invalidation_unavailable"})


def cached_stats(scope: str, load):
    started = monotonic()
    key = version_key(scope)
    try:
        client = get_redis()
        client.set(key, uuid4().hex, nx=True)
        generation = client.get(key)
        day = datetime.now(timezone.utc).date().isoformat()
        data_key = f"{key}:{generation}:{day}"
        cached = client.get(data_key)
        if cached:
            from app.schemas.dashboard import DashboardStats
            return DashboardStats.model_validate_json(cached).model_dump()
    except (RedisError, ValueError):
        return load()
    result = load()
    remaining = int((settings.DASHBOARD_CACHE_SECONDS - (monotonic() - started)) * 1000)
    if remaining > 0:
        try:
            client.eval(PUBLISH, 2, key, data_key, generation, json.dumps(result), remaining)
        except RedisError:
            logger.warning("dashboard_cache_write_unavailable", extra={"event": "cache_write_unavailable"})
    return result


@event.listens_for(Session, "before_flush")
def collect_changes(db, flush_context, instances):
    for row in list(db.new) + list(db.dirty) + list(db.deleted):
        state = inspect(row)
        if state.mapper.local_table.name not in TRACKED:
            continue
        if row in db.dirty and not db.is_modified(row, include_collections=False):
            continue
        companies = db.info.setdefault(PENDING, set())
        company = getattr(row, "empresa_id", None)
        if company is not None:
            companies.add(company)
        companies.update(c for c in state.attrs.empresa_id.history.deleted if c is not None)


@event.listens_for(Session, "after_commit")
def confirm_changes(db):
    invalidate(db.info.pop(PENDING, set()))


@event.listens_for(Session, "after_rollback")
def discard_changes(db):
    db.info.pop(PENDING, None)
