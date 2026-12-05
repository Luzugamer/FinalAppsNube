"""Health checks do not expose connection strings or require authentication."""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from redis.exceptions import RedisError
from app.core.redis_client import get_redis

from app.db.session import get_db

router = APIRouter()


def expected_revisions() -> set[str]:
    backend = Path(__file__).resolve().parents[3]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    return set(ScriptDirectory.from_config(config).get_heads())


@router.get("/live")
def live():
    return {"status": "alive"}


@router.get("/ready")
def ready(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        revisions = set(db.execute(text("SELECT version_num FROM alembic_version")).scalars())
        if revisions != expected_revisions():
            return JSONResponse(status_code=503, content={"status": "not_ready"})
    except SQLAlchemyError:
        db.rollback()
        return JSONResponse(status_code=503, content={"status": "not_ready"})
    return {"status": "ready"}


@router.get("/redis")
def redis_health():
    try:
        get_redis().ping()
    except RedisError:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ready"}
