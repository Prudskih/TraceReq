"""Короткая согласованная читающая транзакция для полностью загруженных снимков."""

from collections.abc import Iterator
from contextlib import contextmanager
from sqlite3 import Connection

from sqlalchemy.orm import Session, sessionmaker


@contextmanager
def read_session(factory: sessionmaker[Session]) -> Iterator[Session]:
    with factory() as session:
        bind = session.get_bind()
        if bind.dialect.name == 'postgresql':
            session.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
        else:
            connection = session.connection()
            raw = connection.connection.driver_connection
            assert isinstance(raw, Connection)
            if not raw.in_transaction:
                connection.exec_driver_sql('BEGIN')
        try:
            yield session
        finally:
            session.rollback()
