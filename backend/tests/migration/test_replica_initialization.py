from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from app.db.session import engine
from app.db.startup import verify_schema
from testing.installation import data_snapshot, seed_sequence_state, startup
from testing.safety import assert_test_database

pytestmark = pytest.mark.migration


@pytest.fixture(autouse=True)
def isolated_schema():
    assert_test_database(engine, "migration")
    def reset():
        with engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
        engine.dispose()
    reset()
    yield
    reset()


def test_two_independent_initializers_are_serialized_on_an_empty_database():
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(startup, ["replicas-initialize-a", "replicas-initialize-b"]))
    assert all(result.returncode == 0 for result in results)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == 4
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0009"
    before = data_snapshot(), seed_sequence_state()
    verify_schema()
    verify_schema()
    assert (data_snapshot(), seed_sequence_state()) == before


def test_serve_only_verification_does_not_bootstrap_an_empty_database():
    with pytest.raises(RuntimeError): verify_schema()
    assert not inspect(engine).get_table_names()


def test_serve_only_verification_does_not_upgrade_or_repair_old_data():
    startup("replicas-before-old-version")
    command.downgrade(Config(str(Path(__file__).resolve().parents[2] / "alembic.ini")), "0008")
    before = data_snapshot(), seed_sequence_state()
    with pytest.raises(RuntimeError): verify_schema()
    assert (data_snapshot(), seed_sequence_state()) == before
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0008"
