from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.init_db import init_db
from app.db.session import SessionLocal, engine, get_db
from app.main import app
from app.models.user import User

pytestmark = pytest.mark.integration


def test_ready_after_real_database_initialization():
    with TestClient(app) as client:
        response = client.get("/health/ready")
    assert response.status_code == 200
    assert "alembic_version" in inspect(engine).get_table_names()


def test_seed_is_repeatable_without_duplicating_users():
    with SessionLocal() as db:
        before = db.query(User).count()
    init_db()
    with SessionLocal() as db:
        assert db.query(User).count() == before


def test_test_photographs_use_temporary_storage():
    assert settings.APP_ENV == "test"
    assert Path(settings.STATIC_DIR).is_absolute()
    assert "/tmp/sistec-tests-" in settings.STATIC_DIR


def test_readiness_reports_real_connection_failure_without_stopping_development():
    unavailable = create_engine(
        "postgresql://sistec_test_user:unused@127.0.0.1:1/siges_test",
        connect_args={"connect_timeout": 2},
    )
    def unavailable_session():
        with Session(unavailable) as session:
            yield session
    app.dependency_overrides[get_db] = unavailable_session
    try:
        with TestClient(app) as client:
            assert client.get("/health/live").status_code == 200
            response = client.get("/health/ready")
            assert response.status_code == 503
            assert response.json() == {"status": "not_ready"}
    finally:
        app.dependency_overrides.pop(get_db, None)
        unavailable.dispose()
