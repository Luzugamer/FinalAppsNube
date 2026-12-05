from unittest.mock import Mock

import pytest

from app.db.transactions import transaction


def session():
    db = Mock()
    db.info = {}
    return db


def test_owner_confirms_once_without_starting_another_transaction():
    db = session()
    with transaction(db):
        db.add("work")
    db.commit.assert_called_once_with()
    db.begin.assert_not_called()
    db.rollback.assert_not_called()
    assert db.info == {}


@pytest.mark.parametrize("at_commit", [False, True])
def test_failure_rolls_back_and_releases_owner(at_commit):
    db = session()
    if at_commit:
        db.commit.side_effect = ValueError("commit failed")
    with pytest.raises(ValueError):
        with transaction(db):
            if not at_commit:
                raise ValueError("work failed")
    db.rollback.assert_called_once_with()
    assert db.commit.call_count == int(at_commit)
    assert db.info == {}


def test_nested_owner_fails_and_outer_operation_rolls_back():
    db = session()
    with pytest.raises(RuntimeError, match="already owns"):
        with transaction(db):
            with transaction(db):
                pass
    db.commit.assert_not_called()
    db.rollback.assert_called_once_with()
    assert db.info == {}
