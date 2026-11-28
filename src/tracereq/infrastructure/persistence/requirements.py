from collections.abc import Sequence
from typing import Any

from sqlalchemy import String, cast, delete, func, or_, select, update
from sqlalchemy.orm import Session

from tracereq.domain.entities import Requirement
from tracereq.domain.enums import RequirementStatus
from tracereq.domain.errors import NotFound
from tracereq.domain.matrix import GraphNode
from tracereq.infrastructure.persistence.mapping import requirement_entity
from tracereq.infrastructure.persistence.models import (
    ApprovalDecisionRow,
    ApprovalRoundMemberRow,
    ApprovalRoundRow,
    RequirementRow,
)


class SqlAlchemyRequirementRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def graph_nodes(
        self,
        project_id: int,
        requirement_ids: Sequence[int] | None = None,
        limit: int | None = None,
        search: str = '',
    ) -> list[GraphNode]:
        query = (
            select(
                RequirementRow.id,
                RequirementRow.title,
                RequirementRow.requirement_type_id,
                RequirementRow.type_label,
                RequirementRow.requirement_type,
                RequirementRow.status_label,
                RequirementRow.status,
            )
            .where(RequirementRow.project_id == project_id)
            .order_by(RequirementRow.id)
        )
        if requirement_ids is not None:
            query = query.where(RequirementRow.id.in_(requirement_ids))
        if limit is not None:
            query = query.limit(limit)
        if search:
            query = query.where(
                or_(
                    RequirementRow.title.icontains(search, autoescape=True),
                    cast(RequirementRow.id, String) == search.strip().lstrip('#'),
                )
            )
        return [
            GraphNode(
                row.id,
                row.title,
                row.requirement_type_id,
                row.type_label or row.requirement_type.value,
                row.status_label or (row.status or RequirementStatus.DRAFT).value,
            )
            for row in self._session.execute(query)
        ]

    def lock(self, project_id: int, requirement_id: int) -> None:
        locked = self._session.scalar(
            update(RequirementRow)
            .where(RequirementRow.project_id == project_id, RequirementRow.id == requirement_id)
            .values(workflow_version=RequirementRow.workflow_version + 1)
            .returning(RequirementRow.id)
        )
        if locked is None:
            raise NotFound('Requirement not found')

    def _conditions(self, project_id: int, filters: dict[str, int], search: str) -> list[Any]:
        conditions = [RequirementRow.project_id == project_id]
        for name, value in filters.items():
            if name == 'pending_user_id':
                decision = (
                    select(ApprovalDecisionRow.id)
                    .where(
                        ApprovalDecisionRow.round_id == ApprovalRoundRow.id,
                        ApprovalDecisionRow.user_id == value,
                    )
                    .exists()
                )
                conditions.append(
                    select(ApprovalRoundRow.id)
                    .join(
                        ApprovalRoundMemberRow,
                        ApprovalRoundMemberRow.round_id == ApprovalRoundRow.id,
                    )
                    .where(
                        ApprovalRoundRow.requirement_id == RequirementRow.id,
                        ApprovalRoundRow.state == 'open',
                        ApprovalRoundMemberRow.user_id == value,
                        ~decision,
                    )
                    .exists()
                )
            elif name in {'requirement_type_id', 'status_id', 'priority_id'}:
                conditions.append(getattr(RequirementRow, name) == value)
        if search:
            conditions.append(
                or_(
                    RequirementRow.title.icontains(search, autoescape=True),
                    RequirementRow.description.icontains(search, autoescape=True),
                    cast(RequirementRow.id, String) == search.strip().lstrip('#'),
                )
            )
        return conditions

    def page(
        self, project_id: int, limit: int, offset: int, filters: dict[str, int], search: str
    ) -> tuple[list[Requirement], int]:
        conditions = self._conditions(project_id, filters, search)
        total = (
            self._session.scalar(
                select(func.count()).select_from(RequirementRow).where(*conditions)
            )
            or 0
        )
        rows = self._session.scalars(
            select(RequirementRow)
            .where(*conditions)
            .order_by(RequirementRow.id)
            .offset(offset)
            .limit(limit)
        )
        return [requirement_entity(row) for row in rows], total

    def type_counts(self, project_id: int, filters: dict[str, int], search: str) -> dict[int, int]:
        return {
            type_id: count
            for type_id, count in self._session.execute(
                select(RequirementRow.requirement_type_id, func.count())
                .where(*self._conditions(project_id, filters, search))
                .group_by(RequirementRow.requirement_type_id)
            )
            if type_id is not None
        }

    def pending_ids(
        self, project_id: int, user_id: int, requirement_ids: Sequence[int]
    ) -> set[int]:
        if not requirement_ids:
            return set()
        return set(
            self._session.scalars(
                select(RequirementRow.id).where(
                    *self._conditions(project_id, {'pending_user_id': user_id}, ''),
                    RequirementRow.id.in_(requirement_ids),
                )
            )
        )

    def get(self, project_id: int, requirement_id: int) -> Requirement | None:
        row = self._session.scalar(
            select(RequirementRow)
            .where(
                RequirementRow.id == requirement_id,
                RequirementRow.project_id == project_id,
            )
            .execution_options(populate_existing=True)
        )
        return requirement_entity(row) if row is not None else None

    def list(self, project_id: int) -> list[Requirement]:
        rows = self._session.scalars(
            select(RequirementRow)
            .where(
                RequirementRow.project_id == project_id,
            )
            .order_by(RequirementRow.id)
        )
        return [requirement_entity(row) for row in rows]

    def add(self, project_id: int, fields: dict[str, Any]) -> Requirement:
        row = RequirementRow(project_id=project_id, **fields)
        self._session.add(row)
        self._session.flush()
        return requirement_entity(row)

    def update(self, project_id: int, requirement_id: int, fields: dict[str, Any]) -> Requirement:
        row = self._session.scalar(
            select(RequirementRow).where(
                RequirementRow.id == requirement_id,
                RequirementRow.project_id == project_id,
            )
        )
        if row is None:
            raise NotFound('Requirement not found')
        for name, value in fields.items():
            setattr(row, name, value)
        self._session.flush()
        return requirement_entity(row)

    def delete(self, requirement_id: int) -> None:
        self._session.execute(delete(RequirementRow).where(RequirementRow.id == requirement_id))

    def delete_for_project(self, project_id: int) -> None:
        self._session.execute(delete(RequirementRow).where(RequirementRow.project_id == project_id))
