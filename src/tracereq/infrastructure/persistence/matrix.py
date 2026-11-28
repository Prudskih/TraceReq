"""Согласованный снимок осей и последовательное чтение позиций, без ORM-кэша связей."""

from collections.abc import Iterator
from contextlib import contextmanager
from itertools import groupby
from sqlite3 import Connection

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from tracereq.domain.matrix import MatrixArea, MatrixAxis, MatrixLink, MatrixSnapshot
from tracereq.infrastructure.persistence.models import (
    CatalogEntryRow,
    LinkRow,
    LinkSlotRow,
    LinkTypeEntryRow,
    RequirementRow,
)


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


def matrix_area(
    factory: sessionmaker[Session],
    project_id: int,
    row_offset: int,
    column_offset: int,
    size: int,
    row_type_id: int | None = None,
    column_type_id: int | None = None,
    group_by_type: bool = False,
) -> MatrixArea:
    with read_session(factory) as session:
        query = (
            select(
                RequirementRow.id,
                RequirementRow.title,
                RequirementRow.requirement_type_id,
                CatalogEntryRow.name,
                CatalogEntryRow.short_label,
                CatalogEntryRow.color,
            )
            .outerjoin(CatalogEntryRow, CatalogEntryRow.id == RequirementRow.requirement_type_id)
            .where(RequirementRow.project_id == project_id)
        )
        order = (
            [RequirementRow.requirement_type_id, RequirementRow.id]
            if group_by_type
            else [RequirementRow.id]
        )

        def axes(type_id, offset):
            selected = (
                query.where(RequirementRow.requirement_type_id == type_id)
                if type_id is not None
                else query
            )
            total = session.scalar(select(func.count()).select_from(selected.subquery())) or 0
            items = tuple(
                MatrixAxis(
                    row.id,
                    row.title,
                    row.requirement_type_id,
                    row.name or '',
                    row.short_label or '',
                    row.color or '',
                )
                for row in session.execute(selected.order_by(*order).offset(offset).limit(size))
            )
            return items, total

        rows, row_total = axes(row_type_id, row_offset)
        columns, column_total = axes(column_type_id, column_offset)
        total = (
            session.scalar(
                select(func.count())
                .select_from(RequirementRow)
                .where(RequirementRow.project_id == project_id)
            )
            or 0
        )
        cells: dict[int, dict[int, str]] = {}
        links = {}
        if rows and columns:
            for record in session.execute(
                select(
                    LinkSlotRow.source_id,
                    LinkSlotRow.target_id,
                    LinkRow.id,
                    LinkRow.source_requirement_id,
                    LinkRow.target_requirement_id,
                    LinkRow.link_type_id,
                    LinkRow.link_type,
                    LinkTypeEntryRow.name,
                    LinkTypeEntryRow.short_label,
                    LinkTypeEntryRow.is_symmetric,
                )
                .join(LinkRow, LinkRow.id == LinkSlotRow.link_id)
                .outerjoin(LinkTypeEntryRow, LinkTypeEntryRow.id == LinkRow.link_type_id)
                .where(
                    LinkSlotRow.source_id.in_([row.id for row in rows]),
                    LinkSlotRow.target_id.in_([column.id for column in columns]),
                )
            ):
                name = record.name or record.link_type.value
                cells.setdefault(record.source_id, {})[record.target_id] = name
                links[record.id] = MatrixLink(
                    record.id,
                    record.source_requirement_id,
                    record.target_requirement_id,
                    record.link_type_id,
                    name,
                    record.short_label or '•',
                    bool(record.is_symmetric),
                )
        return MatrixArea(
            total,
            row_offset,
            column_offset,
            rows,
            columns,
            cells,
            row_total,
            column_total,
            tuple(links.values()),
        )


@contextmanager
def matrix_snapshot(factory: sessionmaker[Session], project_id: int) -> Iterator[MatrixSnapshot]:
    with read_session(factory) as session:
        axes = tuple(
            MatrixAxis(row.id, row.title)
            for row in session.execute(
                select(RequirementRow.id, RequirementRow.title)
                .where(RequirementRow.project_id == project_id)
                .order_by(RequirementRow.id)
            )
        )
        result = session.execute(
            select(
                LinkSlotRow.source_id, LinkSlotRow.target_id, LinkRow.type_label, LinkRow.link_type
            )
            .join(LinkRow, LinkRow.id == LinkSlotRow.link_id)
            .join(RequirementRow, RequirementRow.id == LinkSlotRow.source_id)
            .where(RequirementRow.project_id == project_id)
            .order_by(LinkSlotRow.source_id, LinkSlotRow.target_id),
            execution_options={'stream_results': True, 'yield_per': 512},
        )

        def rows():
            groups = iter(groupby(result, key=lambda row: row.source_id))
            current = next(groups, None)
            for axis in axes:
                if current is not None and current[0] == axis.id:
                    values = {
                        row.target_id: row.type_label or row.link_type.value for row in current[1]
                    }
                    yield axis.id, values
                    current = next(groups, None)
                else:
                    yield axis.id, {}

        try:
            yield MatrixSnapshot(axes, rows())
        finally:
            result.close()
            session.rollback()
