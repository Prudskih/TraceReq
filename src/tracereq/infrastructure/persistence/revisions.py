from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tracereq.domain.errors import Conflict
from tracereq.domain.identity import User
from tracereq.domain.revisions import RequirementProposal, RequirementRevision
from tracereq.infrastructure.persistence.models import (
    RequirementProposalRow,
    RequirementRevisionRow,
)


def proposal_entity(row: RequirementProposalRow) -> RequirementProposal:
    return RequirementProposal(
        row.id,
        row.requirement_id,
        row.base_revision_id,
        row.head_revision_id,
        row.created_by_user_id,
        row.creator_name,
        row.creator_role,
        row.review_state,
        row.created_at,
    )


def revision_entity(row: RequirementRevisionRow) -> RequirementRevision:
    return RequirementRevision(
        row.id,
        row.requirement_id,
        row.proposal_id,
        row.number,
        row.editor_user_id,
        row.editor_name,
        row.created_at,
        row.content,
        row.editor_role,
        row.base_active_revision_id,
    )


class SqlAlchemyRevisionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def set_review_state(self, proposal_id: int, expected_revision_id: int, state: str) -> None:
        changed = self._session.scalar(
            update(RequirementProposalRow)
            .where(
                RequirementProposalRow.id == proposal_id,
                RequirementProposalRow.head_revision_id == expected_revision_id,
            )
            .values(review_state=state)
            .returning(RequirementProposalRow.id)
        )
        if changed is None:
            raise Conflict('Редакция предложения уже изменена')

    def proposals(self, requirement_id: int) -> list[RequirementProposal]:
        return [
            proposal_entity(row)
            for row in self._session.scalars(
                select(RequirementProposalRow)
                .where(RequirementProposalRow.requirement_id == requirement_id)
                .order_by(RequirementProposalRow.id)
            )
        ]

    def proposal(self, requirement_id: int, proposal_id: int) -> RequirementProposal | None:
        row = self._session.scalar(
            select(RequirementProposalRow).where(
                RequirementProposalRow.requirement_id == requirement_id,
                RequirementProposalRow.id == proposal_id,
            )
        )
        return proposal_entity(row) if row else None

    def revision(self, requirement_id: int, revision_id: int) -> RequirementRevision | None:
        row = self._session.scalar(
            select(RequirementRevisionRow).where(
                RequirementRevisionRow.requirement_id == requirement_id,
                RequirementRevisionRow.id == revision_id,
            )
        )
        return revision_entity(row) if row else None

    def page(
        self, requirement_id: int, limit: int, before_id: int | None
    ) -> list[RequirementRevision]:
        query = select(RequirementRevisionRow).where(
            RequirementRevisionRow.requirement_id == requirement_id
        )
        if before_id is not None:
            query = query.where(RequirementRevisionRow.id < before_id)
        return [
            revision_entity(row)
            for row in self._session.scalars(
                query.order_by(RequirementRevisionRow.id.desc()).limit(limit)
            )
        ]

    def start(
        self, requirement_id: int, base_revision_id: int | None, actor: User, role: str
    ) -> RequirementProposal:
        row = RequirementProposalRow(
            requirement_id=requirement_id,
            base_revision_id=base_revision_id,
            created_by_user_id=actor.id,
            creator_name=actor.username,
            creator_role=role,
            review_state='analyst_review'
            if role in {'external_stakeholder', 'product_owner'}
            else 'draft',
        )
        self._session.add(row)
        self._session.flush()
        return proposal_entity(row)

    def append(
        self,
        proposal: RequirementProposal,
        expected_id: int | None,
        actor: User,
        content: dict[str, Any],
        editor_role: str = 'legacy',
        base_active_revision_id: int | None = None,
        review_state: str = 'draft',
    ) -> RequirementRevision:
        if proposal.head_revision_id != expected_id:
            raise Conflict('Предложение уже изменено. Загрузите актуальную редакцию')
        number = (
            self._session.scalar(
                select(func.max(RequirementRevisionRow.number)).where(
                    RequirementRevisionRow.proposal_id == proposal.id
                )
            )
            or 0
        ) + 1
        row = RequirementRevisionRow(
            requirement_id=proposal.requirement_id,
            proposal_id=proposal.id,
            number=number,
            editor_user_id=actor.id,
            editor_name=actor.username,
            content=content,
            editor_role=editor_role,
            base_active_revision_id=base_active_revision_id,
        )
        self._session.add(row)
        self._session.flush()
        advanced = self._session.scalar(
            update(RequirementProposalRow)
            .where(
                RequirementProposalRow.id == proposal.id,
                RequirementProposalRow.head_revision_id == expected_id,
            )
            .values(
                head_revision_id=row.id,
                review_state=review_state,
            )
            .returning(RequirementProposalRow.id)
        )
        if advanced is None:
            raise Conflict('Предложение уже изменено. Загрузите актуальную редакцию')
        return revision_entity(row)
