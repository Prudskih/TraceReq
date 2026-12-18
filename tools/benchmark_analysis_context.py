"""Measure context selection in a temporary SQLite database or isolated PostgreSQL schema."""

import argparse
import gc
import hashlib
import json
import os
import tracemalloc
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from sqlalchemy import create_engine, event, insert, update
from sqlalchemy.orm import sessionmaker

from tracereq.domain.enums import RequirementType
from tracereq.infrastructure.opencode_prompt import OpenCodeRequestBudget
from tracereq.infrastructure.persistence.analysis import SqlAlchemyAnalysisContextReader
from tracereq.infrastructure.persistence.models import (
    Base,
    ProjectRow,
    RequirementProposalRow,
    RequirementRevisionRow,
    RequirementRow,
)

SIZE = 10_000


@contextmanager
def database(postgres):
    with TemporaryDirectory() as tmp:
        if postgres:
            admin = create_engine(os.environ['TRACEREQ_TEST_POSTGRES_URL'])
            if admin.dialect.name != 'postgresql':
                raise ValueError('Expected a PostgreSQL test database')
            schema = 'context_' + uuid4().hex
            with admin.begin() as connection:
                connection.exec_driver_sql(f'CREATE SCHEMA {schema}')
            url = admin.url.update_query_dict({'options': f'-csearch_path={schema}'})
        else:
            url = f'sqlite:///{Path(tmp).as_posix()}/context.db'
        engine = create_engine(url)
        try:
            Base.metadata.create_all(engine)
            yield engine
        finally:
            engine.dispose()
            if postgres:
                with admin.begin() as connection:
                    connection.exec_driver_sql(f'DROP SCHEMA {schema} CASCADE')
                admin.dispose()


def seed(engine):
    text = ('Пользователь получает уведомление о доставке заказа. ' * 50)[:2048]
    with engine.begin() as connection:
        connection.execute(insert(ProjectRow), {'id': 1, 'name': 'Benchmark'})
        for start in range(1, SIZE + 1, 500):
            ids = range(start, start + 500)
            connection.execute(
                insert(RequirementRow),
                [
                    dict(
                        id=i,
                        project_id=1,
                        title=f'Заказ {i}',
                        requirement_type=RequirementType.BUSINESS,
                    )
                    for i in ids
                ],
            )
            connection.execute(
                insert(RequirementProposalRow),
                [
                    dict(
                        id=i,
                        requirement_id=i,
                        creator_name='Test',
                        creator_role='analyst',
                        review_state='draft',
                    )
                    for i in ids
                ],
            )
            connection.execute(
                insert(RequirementRevisionRow),
                [
                    dict(
                        id=i,
                        requirement_id=i,
                        proposal_id=i,
                        number=1,
                        editor_name='Test',
                        content={'title': f'Заказ {i}', 'description': text},
                    )
                    for i in ids
                ],
            )
        connection.execute(update(RequirementRow).values(active_revision_id=RequirementRow.id))
        connection.execute(
            update(RequirementProposalRow).values(head_revision_id=RequirementProposalRow.id)
        )
        for table in ('requirements', 'requirement_revisions', 'links'):
            connection.exec_driver_sql(f'ANALYZE {table}')


def measure(engine):
    budget = OpenCodeRequestBudget('openai', 'benchmark', 200_000, 32_000)
    reader = SqlAlchemyAnalysisContextReader(sessionmaker(engine), fits=budget.fits)
    snapshots = []

    @event.listens_for(engine, 'begin')
    def begin(connection):
        connection.info['started'] = perf_counter()

    @event.listens_for(engine, 'rollback')
    def rollback(connection):
        snapshots.append(perf_counter() - connection.info.pop('started'))

    for operation in (reader.load, reader.preview):
        operation(1, 1, 1)  # Warm up the SQL and model caches.
        snapshots.clear()
        durations = []
        for _ in range(3):
            start = perf_counter()
            result = operation(1, 1, 1)
            durations.append(perf_counter() - start)
            del result
        assert len(snapshots) == 3
        held = median(snapshots)
        gc.collect()
        tracemalloc.start()
        result = operation(1, 1, 1)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        scope = result.scope if operation == reader.preview else result.context_scope
        assert scope.matching_count == SIZE - 1 and scope.selected_count == 20
        digest = hashlib.sha256(json.dumps(asdict(result), sort_keys=True).encode()).hexdigest()
        print(
            json.dumps(
                dict(
                    database=engine.dialect.name,
                    operation=operation.__name__,
                    count=SIZE,
                    matching=scope.matching_count,
                    selected=scope.selected_count,
                    median_seconds=round(median(durations), 3),
                    snapshot_seconds=round(held, 3),
                    peak_mib=round(peak / 2**20, 2),
                    sha256=digest,
                )
            ),
            flush=True,
        )
        del result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--postgres', action='store_true', help='Use TRACEREQ_TEST_POSTGRES_URL')
    with database(parser.parse_args().postgres) as engine:
        seed(engine)
        measure(engine)
