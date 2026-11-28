"""Явное применение упакованных миграций к выбранной базе."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, inspect

from tracereq.infrastructure.persistence.database import create_database_engine
from tracereq.settings import Settings


def migrate_connection(connection: Connection) -> None:
    """Начальная миграция допустима только для пустой схемы."""
    tables = set(inspect(connection).get_table_names())
    if tables and 'alembic_version' not in tables:
        raise ValueError(
            'Unversioned database is not empty; use a new database. Legacy data is not migrated.'
        )
    config = Config()
    config.set_main_option('script_location', str(Path(__file__).with_name('migrations')))
    config.attributes['connection'] = connection
    command.upgrade(config, 'head')


def upgrade_database(settings: Settings) -> None:
    """Обновить схему отдельной командой; веб-сервер этот сценарий не вызывает."""
    engine = create_database_engine(settings)
    try:
        if engine.dialect.name == 'sqlite':
            database = engine.url.database
            if not database or database == ':memory:' or engine.url.query:
                raise ValueError('upgrade-db requires a SQLite file without URL query parameters')
            Path(database).parent.mkdir(parents=True, exist_ok=True)
        elif engine.dialect.name != 'postgresql':
            raise ValueError('upgrade-db supports only SQLite and PostgreSQL')
        with engine.begin() as connection:
            migrate_connection(connection)
    finally:
        engine.dispose()
