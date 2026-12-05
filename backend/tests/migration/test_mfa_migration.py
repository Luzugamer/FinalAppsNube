from pathlib import Path
import time

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect, text

from app.db.init_db import init_db
from app.db.session import SessionLocal, engine
from app.db.startup import create_bootstrap_schema
from app.models.user import User
from app.models.user_mfa import UserMfa
from app.services.mfa_crypto import encrypt_secret, recovery_codes
from testing.installation import data_snapshot, live_api, startup
from testing.safety import assert_test_database

pytestmark = [pytest.mark.migration, pytest.mark.mfa]


@pytest.fixture(autouse=True)
def empty_mfa_database():
    assert_test_database(engine, "migration")
    def reset():
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        engine.dispose()
    reset()
    yield
    reset()


def config():
    return Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))


def test_upgrade_from_0008_preserves_accounts_and_leaves_mfa_opt_in():
    create_bootstrap_schema()
    command.stamp(config(), "0005")
    command.upgrade(config(), "0008")
    init_db()
    before = data_snapshot()
    assert "user_mfa" not in inspect(engine).get_table_names()
    command.upgrade(config(), "head")
    assert data_snapshot(before) == before
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009"
        assert connection.execute(text("SELECT count(*) FROM user_mfa")).scalar_one() == 0
    with live_api("mfa-migration-defaults") as client:
        response = client.post("/api/auth/login", json={"email": "admin@sistec.com", "password": "Admin123!"})
        assert response.status_code == 200 and response.json()["mfa_required"] is False


def test_restart_preserves_encrypted_credentials_versions_and_replay_state():
    import pyotp
    startup("mfa-fresh")
    secret = pyotp.random_base32()
    with SessionLocal() as db:
        root = db.query(User).filter_by(email="superadmin@sistec.com").one()
        user_id = root.id
        codes, hashes = recovery_codes(user_id)
        db.add(UserMfa(user_id=user_id, enabled=True, encrypted_secret=encrypt_secret(user_id, secret),
            last_totp_step=int(time.time()) // 30 - 2, auth_version=7, recovery_hashes=hashes))
        db.commit()
    before = data_snapshot()
    startup("mfa-second-start")
    assert data_snapshot() == before
    with live_api("mfa-after-restart") as client:
        login = client.post("/api/auth/login", json={"email": "superadmin@sistec.com", "password": "SuperAdmin123!"})
        assert login.status_code == 200 and login.json()["mfa_required"] and "access_token" not in login.json()
        response = client.post("/api/auth/mfa/verify-login", json={
            "challenge_id": login.json()["challenge_id"], "code": pyotp.TOTP(secret).now()})
        assert response.status_code == 200 and response.json()["mfa_verified"]
    after_login = data_snapshot()
    startup("mfa-third-start")
    assert data_snapshot() == after_login
