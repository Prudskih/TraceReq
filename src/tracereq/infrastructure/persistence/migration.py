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
        with engine.begin() as connection:
            migrate_connection(connection)
    finally:
        engine.dispose()
