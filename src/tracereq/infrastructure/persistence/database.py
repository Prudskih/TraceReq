"""Создание engine не открывает соединение и не меняет схему БД."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from tracereq.settings import Settings

POOL_SIZE = 5
MAX_OVERFLOW = 10


def create_database_engine(settings: Settings) -> Engine:
    try:
        url = make_url(settings.database_url)
    except (ArgumentError, ValueError):
        raise ValueError('DATABASE_URL must be a valid PostgreSQL URL') from None
    if url.drivername == 'postgresql':
        url = url.set(drivername='postgresql+psycopg')
    elif url.drivername != 'postgresql+psycopg':
        raise ValueError(
            'DATABASE_URL must use PostgreSQL (postgresql:// or postgresql+psycopg://)'
        )
    return create_engine(url, pool_pre_ping=True, pool_size=POOL_SIZE, max_overflow=MAX_OVERFLOW)
