"""Короткая согласованная читающая транзакция для полностью загруженных снимков."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session, sessionmaker


@contextmanager
def read_session(factory: sessionmaker[Session]) -> Iterator[Session]:
    with factory() as session, read_snapshot(session):
        yield session


@contextmanager
def read_snapshot(session: Session) -> Iterator[None]:
    """Open a consistent snapshot before the first read on an idle session."""
    if session.in_transaction():
        raise RuntimeError('A read snapshot requires a fresh transaction')
    try:
        session.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
        yield
    finally:
        session.rollback()
