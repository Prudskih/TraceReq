from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracereq.domain.catalogs import (
    INITIAL_CATALOGS,
    LINK_LABELS,
    TYPE_APPEARANCE,
    CatalogEntry,
    CatalogKind,
    available_label,
)
from tracereq.domain.errors import NotFound
from tracereq.infrastructure.persistence.models import CatalogEntryRow, LinkTypeEntryRow


def catalog_entity(row: CatalogEntryRow | LinkTypeEntryRow) -> CatalogEntry:
    if isinstance(row, LinkTypeEntryRow):
        return CatalogEntry(
            row.id,
            row.project_id,
            CatalogKind.LINK_TYPE,
            row.code,
            row.name,
            row.is_active,
            row.is_symmetric,
            row.short_label,
        )
    return CatalogEntry(
        row.id,
        row.project_id,
        row.kind,
        row.code,
        row.name,
        row.is_active,
        short_label=row.short_label,
        color=row.color,
    )


class SqlAlchemyCatalogRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def entries(self, project_id: int, kind: CatalogKind) -> list[CatalogEntry]:
        if kind == CatalogKind.LINK_TYPE:
            return [
                catalog_entity(row)
                for row in self._session.scalars(
                    select(LinkTypeEntryRow)
                    .where(LinkTypeEntryRow.project_id == project_id)
                    .order_by(LinkTypeEntryRow.id)
                )
            ]
        rows = self._session.scalars(
            select(CatalogEntryRow)
            .where(CatalogEntryRow.project_id == project_id, CatalogEntryRow.kind == kind)
            .order_by(CatalogEntryRow.id)
        )
        return [catalog_entity(row) for row in rows]

    def get(self, project_id: int, kind: CatalogKind, entry_id: int) -> CatalogEntry | None:
        if kind == CatalogKind.LINK_TYPE:
            link_row = self._session.scalar(
                select(LinkTypeEntryRow).where(
                    LinkTypeEntryRow.project_id == project_id, LinkTypeEntryRow.id == entry_id
                )
            )
            return catalog_entity(link_row) if link_row else None
        row = self._session.scalar(
            select(CatalogEntryRow).where(
                CatalogEntryRow.project_id == project_id,
                CatalogEntryRow.kind == kind,
                CatalogEntryRow.id == entry_id,
            )
        )
        return catalog_entity(row) if row else None

    def find(self, project_id: int, kind: CatalogKind, code_or_name: str) -> CatalogEntry | None:
        if kind == CatalogKind.LINK_TYPE:
            link_row = self._session.scalar(
                select(LinkTypeEntryRow).where(
                    LinkTypeEntryRow.project_id == project_id, LinkTypeEntryRow.code == code_or_name
                )
            )
            return catalog_entity(link_row) if link_row else None
        row = self._session.scalar(
            select(CatalogEntryRow).where(
                CatalogEntryRow.project_id == project_id,
                CatalogEntryRow.kind == kind,
                CatalogEntryRow.code == code_or_name,
            )
        )
        return catalog_entity(row) if row else None

    def seed(self, project_id: int) -> None:
        self._session.add_all(
            [
                CatalogEntryRow(
                    project_id=project_id,
                    kind=kind,
                    code=code,
                    name=name,
                    is_active=True,
                    short_label=TYPE_APPEARANCE.get(code, (None, None))[0]
                    if kind == CatalogKind.REQUIREMENT_TYPE
                    else None,
                    color=TYPE_APPEARANCE.get(code, (None, None))[1]
                    if kind == CatalogKind.REQUIREMENT_TYPE
                    else None,
                )
                for kind, entries in INITIAL_CATALOGS.items()
                if kind != CatalogKind.LINK_TYPE
                for code, name in entries
            ]
        )
        self._session.add_all(
            [
                LinkTypeEntryRow(
                    project_id=project_id,
                    code=code,
                    name=name,
                    is_active=True,
                    is_symmetric=code == 'CONTRADICTS',
                    short_label=LINK_LABELS[code],
                )
                for code, name in INITIAL_CATALOGS[CatalogKind.LINK_TYPE]
            ]
        )
        self._session.flush()

    def add(
        self,
        project_id: int,
        kind: CatalogKind,
        name: str,
        short_label: str | None = None,
        color: str | None = None,
    ) -> CatalogEntry:
        if kind == CatalogKind.LINK_TYPE:
            link_row = LinkTypeEntryRow(
                project_id=project_id,
                code=uuid4().hex,
                name=name,
                is_active=True,
                is_symmetric=False,
                short_label=short_label
                or available_label(
                    name,
                    {
                        entry.short_label
                        for entry in self.entries(project_id, kind)
                        if entry.short_label
                    },
                ),
            )
            self._session.add(link_row)
            self._session.flush()
            return catalog_entity(link_row)
        row = CatalogEntryRow(
            project_id=project_id,
            kind=kind,
            code=uuid4().hex,
            name=name,
            is_active=True,
            short_label=(short_label or available_label(name, set()))
            if kind == CatalogKind.REQUIREMENT_TYPE
            else None,
            color=(color or '#526f8a') if kind == CatalogKind.REQUIREMENT_TYPE else None,
        )
        self._session.add(row)
        self._session.flush()
        return catalog_entity(row)

    def update(self, kind: CatalogKind, entry_id: int, fields: dict[str, Any]) -> CatalogEntry:
        row: CatalogEntryRow | LinkTypeEntryRow | None
        if kind == CatalogKind.LINK_TYPE:
            row = self._session.get(LinkTypeEntryRow, entry_id)
        else:
            row = self._session.get(CatalogEntryRow, entry_id)
        if row is None:
            raise NotFound('Catalog entry not found')
        for field, value in fields.items():
            setattr(row, field, value)
        self._session.flush()
        return catalog_entity(row)
