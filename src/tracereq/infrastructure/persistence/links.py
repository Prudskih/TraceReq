from collections.abc import Sequence

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from tracereq.domain.catalogs import CatalogEntry
from tracereq.domain.entities import Link
from tracereq.domain.enums import LinkType
from tracereq.infrastructure.persistence.mapping import link_entity
from tracereq.infrastructure.persistence.models import LinkRow, LinkSlotRow, RequirementRow


class SqlAlchemyLinkRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, link_id: int) -> Link | None:
        row = self._session.get(LinkRow, link_id)
        return link_entity(row) if row is not None else None

    def list_for_requirements(self, requirement_ids: Sequence[int]) -> list[Link]:
        if not requirement_ids:
            return []
        # Correlate each lookup with a link. Joining both requirements by project first
        # can enumerate every pair in a freshly loaded project before PostgreSQL ANALYZE.
        active_project = select(RequirementRow.project_id).where(
            RequirementRow.archived_at.is_(None)
        )
        source_project = active_project.where(
            RequirementRow.id == LinkRow.source_requirement_id
        ).scalar_subquery()
        target_project = active_project.where(
            RequirementRow.id == LinkRow.target_requirement_id
        ).scalar_subquery()
        return [
            link_entity(row)
            for row in self._session.scalars(
                select(LinkRow)
                .where(
                    or_(
                        LinkRow.source_requirement_id.in_(requirement_ids),
                        LinkRow.target_requirement_id.in_(requirement_ids),
                    ),
                    # An archived or missing endpoint yields NULL and fails equality.
                    source_project == target_project,
                )
                .order_by(LinkRow.id)
            )
        ]

    def project_id(self, link_id: int) -> int | None:
        return self._session.scalar(
            select(RequirementRow.project_id)
            .join(LinkRow, LinkRow.source_requirement_id == RequirementRow.id)
            .where(LinkRow.id == link_id)
        )

    def list_for_project(self, project_id: int) -> list[Link]:
        ids = select(RequirementRow.id).where(
            RequirementRow.project_id == project_id, RequirementRow.archived_at.is_(None)
        )
        rows = self._session.scalars(
            select(LinkRow)
            .where(
                LinkRow.source_requirement_id.in_(ids),
                LinkRow.target_requirement_id.in_(ids),
            )
            .order_by(LinkRow.id)
        )
        return [link_entity(row) for row in rows]

    def in_rectangle(self, row_ids: Sequence[int], column_ids: Sequence[int]) -> list[Link]:
        if not row_ids or not column_ids:
            return []
        return [
            link_entity(row)
            for row in self._session.scalars(
                select(LinkRow)
                .join(LinkSlotRow, LinkSlotRow.link_id == LinkRow.id)
                .where(LinkSlotRow.source_id.in_(row_ids), LinkSlotRow.target_id.in_(column_ids))
                .distinct()
                .order_by(LinkRow.id)
            )
        ]

    def add(self, source_id: int, target_id: int, link_type: CatalogEntry) -> Link:
        if link_type.is_symmetric:
            source_id, target_id = sorted((source_id, target_id))
        row = LinkRow(
            source_requirement_id=source_id,
            target_requirement_id=target_id,
            link_type=LinkType.__members__.get(link_type.code, LinkType.DEPENDS_ON),
            link_type_id=link_type.id,
        )
        self._session.add(row)
        self._session.flush()
        self._session.add(LinkSlotRow(source_id=source_id, target_id=target_id, link_id=row.id))
        if link_type.is_symmetric:
            self._session.add(LinkSlotRow(source_id=target_id, target_id=source_id, link_id=row.id))
        self._session.flush()
        return link_entity(row)

    def delete(self, link_id: int) -> None:
        self._session.execute(delete(LinkRow).where(LinkRow.id == link_id))

    def delete_for_requirements(self, requirement_ids: Sequence[int]) -> None:
        if requirement_ids:
            self._session.execute(
                delete(LinkRow).where(
                    or_(
                        LinkRow.source_requirement_id.in_(requirement_ids),
                        LinkRow.target_requirement_id.in_(requirement_ids),
                    )
                )
            )
