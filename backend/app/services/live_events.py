"""Small post-commit invalidation notices; PostgreSQL remains the source of truth."""
import json
import logging

from redis.exceptions import RedisError
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from app.core.redis_client import get_redis, namespace

logger = logging.getLogger(__name__)
ROWS = "live_pending_rows"
CHANGES = "live_pending_changes"
TOPICS = {"clients": {"dashboard"}, "products": {"dashboard"},
    "services": {"dashboard", "services", "payments"},
    "payments": {"dashboard", "payments"}, "service_items": {"services", "payments"}}
MAX_IDS = 100


def channel():
    return f"{namespace()}:live:v1"


def merge_notices(left, right):
    services = set(left.get("service_ids", [])) | set(right.get("service_ids", []))
    companies = set(left.get("company_ids", [])) | set(right.get("company_ids", []))
    global_resync = (len(companies) > MAX_IDS
        or (left.get("resync") and not left.get("company_ids"))
        or (right.get("resync") and not right.get("company_ids")))
    resync = bool(global_resync or left.get("resync") or right.get("resync") or len(services) > MAX_IDS)
    return {"topics": sorted(set(left.get("topics", [])) | set(right.get("topics", []))),
        "service_ids": [] if resync else sorted(services),
        "company_ids": [] if global_resync else sorted(companies), "resync": resync}


def publish_changes(changes):
    if not changes:
        return
    payload = {"changes": [{"company_id": company, **notice} for company, notice in changes.items()]}
    try:
        get_redis().publish(channel(), json.dumps(payload, separators=(",", ":")))
    except RedisError:
        # A failed best-effort notice must never turn a committed write into an error.
        logger.warning("live_publish_unavailable", extra={"event": "live_publish_unavailable"})


@event.listens_for(Session, "before_flush")
def collect_changes(db, flush_context, instances):
    for row in list(db.new) + list(db.dirty) + list(db.deleted):
        state = inspect(row)
        table = state.mapper.local_table.name
        if table not in TOPICS or (row in db.dirty and not db.is_modified(row, include_collections=False)):
            continue
        companies = {getattr(row, "empresa_id", None), *state.attrs.empresa_id.history.deleted} - {None}
        db.info.setdefault(ROWS, []).append((row, table, companies))


@event.listens_for(Session, "after_flush_postexec")
def materialize_changes(db, flush_context):
    # Newly inserted order IDs are available now, before commit expires ORM state.
    changes = db.info.setdefault(CHANGES, {})
    for row, table, companies in db.info.pop(ROWS, []):
        service_id = row.id if table == "services" else getattr(row, "servicio_id", None)
        notice = {"topics": TOPICS[table], "service_ids": [service_id] if service_id else []}
        for company in companies:
            changes[company] = merge_notices(changes.get(company, {}), {**notice, "company_ids": [company]})


@event.listens_for(Session, "after_commit")
def confirm_changes(db):
    publish_changes(db.info.pop(CHANGES, {}))
    db.info.pop(ROWS, None)


@event.listens_for(Session, "after_rollback")
def discard_changes(db):
    db.info.pop(ROWS, None)
    db.info.pop(CHANGES, None)
