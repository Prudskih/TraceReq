"""Транзакционное хранилище; правила ролей и завершения задаёт прикладной слой."""

from collections.abc import Sequence

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from tracereq.domain.approvals import (
    ApprovalAction,
    ApprovalConfiguration,
    ApprovalDecision,
    ApprovalMode,
    ApprovalParticipant,
    ApprovalRound,
    ProposalReview,
    ReviewAction,
)
from tracereq.domain.errors import Conflict
from tracereq.domain.identity import User
from tracereq.infrastructure.persistence.models import (
    ApprovalConfigurationMemberRow,
    ApprovalConfigurationRow,
    ApprovalDecisionRow,
    ApprovalRoundMemberRow,
    ApprovalRoundRow,
    ProposalReviewRow,
    utc_now,
)


def decision_entity(row: ApprovalDecisionRow) -> ApprovalDecision:
    return ApprovalDecision(
        row.id, row.round_id, row.user_id, row.username, row.action, row.comment, row.created_at
    )


class SqlAlchemyApprovalRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def active_round(self, requirement_id: int) -> ApprovalRound | None:
        row = self._session.scalar(
            select(ApprovalRoundRow).where(
                ApprovalRoundRow.requirement_id == requirement_id, ApprovalRoundRow.state == 'open'
            )
        )
        return self._entities([row])[0] if row else None

    def locate_round(self, round_id: int) -> int | None:
        return self._session.scalar(
            select(ApprovalRoundRow.requirement_id).where(ApprovalRoundRow.id == round_id)
        )

    def add_review(
        self, proposal_id: int, revision_id: int, actor: User, action: ReviewAction, comment: str
    ) -> ProposalReview:
        row = ProposalReviewRow(
            proposal_id=proposal_id,
            revision_id=revision_id,
            reviewer_user_id=actor.id,
            reviewer_name=actor.username,
            action=action,
            comment=comment,
        )
        self._session.add(row)
        self._session.flush()
        return self._review_entity(row)

    def _review_entity(self, row: ProposalReviewRow) -> ProposalReview:
        return ProposalReview(
            row.id,
            row.proposal_id,
            row.revision_id,
            row.reviewer_user_id,
            row.reviewer_name,
            row.action,
            row.comment,
            row.created_at,
        )

    def reviews(self, proposal_id: int) -> list[ProposalReview]:
        return [
            self._review_entity(row)
            for row in self._session.scalars(
                select(ProposalReviewRow)
                .where(ProposalReviewRow.proposal_id == proposal_id)
                .order_by(ProposalReviewRow.id.desc())
            )
        ]

    def configuration(self, proposal_id: int) -> ApprovalConfiguration:
        row = self._session.get(ApprovalConfigurationRow, proposal_id)
        if row is None:
            return ApprovalConfiguration(proposal_id, None, frozenset(), 0)
        ids = self._session.scalars(
            select(ApprovalConfigurationMemberRow.user_id).where(
                ApprovalConfigurationMemberRow.proposal_id == proposal_id
            )
        )
        return ApprovalConfiguration(proposal_id, row.mode, frozenset(ids), row.version)

    def save_configuration(
        self,
        proposal_id: int,
        expected_version: int,
        mode: ApprovalMode | None,
        approver_ids: frozenset[int],
    ) -> ApprovalConfiguration:
        if expected_version == 0:
            self._session.add(
                ApprovalConfigurationRow(proposal_id=proposal_id, mode=mode, version=1)
            )
            self._session.flush()
        else:
            changed = self._session.scalar(
                update(ApprovalConfigurationRow)
                .where(
                    ApprovalConfigurationRow.proposal_id == proposal_id,
                    ApprovalConfigurationRow.version == expected_version,
                )
                .values(mode=mode, version=expected_version + 1)
                .returning(ApprovalConfigurationRow.proposal_id)
            )
            if changed is None:
                raise Conflict('Настройки согласования уже изменены. Загрузите актуальные данные')
        self._session.execute(
            delete(ApprovalConfigurationMemberRow).where(
                ApprovalConfigurationMemberRow.proposal_id == proposal_id
            )
        )
        self._session.add_all(
            [
                ApprovalConfigurationMemberRow(proposal_id=proposal_id, user_id=user_id)
                for user_id in sorted(approver_ids)
            ]
        )
        self._session.flush()
        return ApprovalConfiguration(proposal_id, mode, approver_ids, expected_version + 1)

    def _entities(self, rows: Sequence[ApprovalRoundRow]) -> list[ApprovalRound]:
        if not rows:
            return []
        participants: dict[int, list[ApprovalParticipant]] = {}
        for member in self._session.scalars(
            select(ApprovalRoundMemberRow)
            .where(ApprovalRoundMemberRow.round_id.in_([row.id for row in rows]))
            .order_by(ApprovalRoundMemberRow.user_id)
        ):
            participants.setdefault(member.round_id, []).append(
                ApprovalParticipant(member.user_id, member.username)
            )
        return [
            ApprovalRound(
                row.id,
                row.requirement_id,
                row.proposal_id,
                row.revision_id,
                row.mode,
                tuple(participants.get(row.id, [])),
                row.state,
                row.version,
                row.started_by_user_id,
                row.started_by_name,
                row.started_at,
                row.finished_at,
            )
            for row in rows
        ]

    def rounds(self, requirement_id: int, limit: int, before_id: int | None) -> list[ApprovalRound]:
        query = select(ApprovalRoundRow).where(ApprovalRoundRow.requirement_id == requirement_id)
        if before_id is not None:
            query = query.where(ApprovalRoundRow.id < before_id)
        rows = list(self._session.scalars(query.order_by(ApprovalRoundRow.id.desc()).limit(limit)))
        return self._entities(rows)

    def get_round(self, requirement_id: int, round_id: int) -> ApprovalRound | None:
        row = self._session.scalar(
            select(ApprovalRoundRow).where(
                ApprovalRoundRow.requirement_id == requirement_id, ApprovalRoundRow.id == round_id
            )
        )
        return self._entities([row])[0] if row else None

    def start_round(
        self,
        requirement_id: int,
        proposal_id: int,
        revision_id: int,
        mode: ApprovalMode,
        approvers: Sequence[User],
        actor: User,
    ) -> ApprovalRound:
        row = ApprovalRoundRow(
            requirement_id=requirement_id,
            proposal_id=proposal_id,
            revision_id=revision_id,
            mode=mode,
            state='open',
            version=1,
            started_by_user_id=actor.id,
            started_by_name=actor.username,
        )
        self._session.add(row)
        self._session.flush()
        self._session.add_all(
            [
                ApprovalRoundMemberRow(round_id=row.id, user_id=user.id, username=user.username)
                for user in approvers
            ]
        )
        self._session.flush()
        return self._entities([row])[0]

    def advance_round(self, round_id: int, expected_version: int, state: str) -> None:
        changed = self._session.scalar(
            update(ApprovalRoundRow)
            .where(
                ApprovalRoundRow.id == round_id,
                ApprovalRoundRow.version == expected_version,
                ApprovalRoundRow.state == 'open',
            )
            .values(
                version=expected_version + 1,
                state=state,
                finished_at=None if state == 'open' else utc_now(),
            )
            .returning(ApprovalRoundRow.id)
        )
        if changed is None:
            raise Conflict('Раунд уже изменён или завершён. Загрузите актуальные данные')

    def decisions(self, round_id: int) -> list[ApprovalDecision]:
        return [
            decision_entity(row)
            for row in self._session.scalars(
                select(ApprovalDecisionRow)
                .where(ApprovalDecisionRow.round_id == round_id)
                .order_by(ApprovalDecisionRow.id)
            )
        ]

    def add_decision(
        self, round_id: int, actor: User, action: ApprovalAction, comment: str
    ) -> ApprovalDecision:
        row = ApprovalDecisionRow(
            round_id=round_id,
            user_id=actor.id,
            username=actor.username,
            action=action,
            comment=comment,
        )
        self._session.add(row)
        self._session.flush()
        return decision_entity(row)
