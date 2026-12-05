"""Explicit transaction ownership for one business operation per Session."""

from contextlib import contextmanager
from collections.abc import Iterator

from sqlalchemy.orm import Session

_OWNER = "sistec_transaction_owner"


@contextmanager
def transaction(db: Session) -> Iterator[None]:
    """Include authentication's autobegun transaction, then commit exactly once.

    Nested owners are programming errors: helpers must only add or flush.
    Results must be materialized inside the block, before the final commit.
    """
    if db.info.get(_OWNER):
        raise RuntimeError("A business operation already owns this transaction")
    db.info[_OWNER] = True
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.info.pop(_OWNER, None)
