"""Периодическая очистка архива в процессе приложения."""

import logging
from datetime import UTC, datetime
from pathlib import Path

from anyio import sleep, to_thread
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from tracereq.application.requirement_archive import purge_archive_batch
from tracereq.domain.entities import ARCHIVE_RETENTION
from tracereq.domain.errors import Conflict
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork

logger = logging.getLogger(__name__)
CLEANUP_INTERVAL_SECONDS = 60
BATCH_SIZE = 100


def _purge_batch(factory: sessionmaker[Session], cutoff: datetime, sqlite_file: Path | None) -> int:
    # Leave file creation to the explicit database initialization command.
    if sqlite_file is not None and not sqlite_file.is_file():
        return 0
    with SqlAlchemyUnitOfWork(factory) as uow:
        return purge_archive_batch(uow, cutoff, BATCH_SIZE)


async def clean_expired_archives(factory: sessionmaker[Session], database_url: URL) -> None:
    filename = database_url.database if database_url.get_backend_name() == 'sqlite' else None
    sqlite_file = Path(filename) if filename and filename != ':memory:' else None
    while True:
        await sleep(CLEANUP_INTERVAL_SECONDS)
        cutoff = datetime.now(UTC).replace(tzinfo=None) - ARCHIVE_RETENTION
        try:
            while (
                await to_thread.run_sync(_purge_batch, factory, cutoff, sqlite_file) == BATCH_SIZE
            ):
                pass
        except (Conflict, SQLAlchemyError):
            logger.warning('Archive cleanup failed. It will retry on the next interval.')
