"""Запись эскалации и её завершения без самостоятельной фиксации транзакции."""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tracereq.domain.errors import Conflict
from tracereq.domain.escalations import Escalation
from tracereq.domain.identity import User
from tracereq.infrastructure.persistence.models import EscalationRow, utc_now


def entity(row: EscalationRow) -> Escalation:
    return Escalation(
        row.id,
        row.requirement_id,
        row.base_active_revision_id,
        row.target_revision_id,
        row.initiator_user_id,
        row.initiator_name,
        row.reason,
        row.state,
        row.created_at,
        row.closed_at,
        row.closed_by_user_id,
        row.closed_by_name,
        row.resolution,
        row.resolution_reason,
        row.published_revision_id,
    )


class SqlAlchemyEscalationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def active(self, requirement_id: int) -> Escalation | None:
        row = self._session.scalar(
            select(EscalationRow).where(
                EscalationRow.requirement_id == requirement_id, EscalationRow.state == 'open'
            )
        )
        return entity(row) if row else None

    def get(self, requirement_id: int, escalation_id: int) -> Escalation | None:
        row = self._session.scalar(
            select(EscalationRow).where(
                EscalationRow.requirement_id == requirement_id, EscalationRow.id == escalation_id
            )
        )
        return entity(row) if row else None

    def page(self, requirement_id: int, limit: int, before_id: int | None) -> list[Escalation]:
        query = select(EscalationRow).where(EscalationRow.requirement_id == requirement_id)
        if before_id is not None:
            query = query.where(EscalationRow.id < before_id)
        return [
            entity(row)
            for row in self._session.scalars(query.order_by(EscalationRow.id.desc()).limit(limit))
        ]

    def open(
        self,
        requirement_id: int,
        base_active_revision_id: int | None,
        target_revision_id: int | None,
        actor: User,
        reason: str,
    ) -> Escalation:
        row = EscalationRow(
            requirement_id=requirement_id,
            base_active_revision_id=base_active_revision_id,
            target_revision_id=target_revision_id,
            initiator_user_id=actor.id,
            initiator_name=actor.username,
            reason=reason,
            state='open',
        )
        self._session.add(row)
        self._session.flush()
        return entity(row)

    def close(
        self,
        requirement_id: int,
        escalation_id: int,
        actor: User,
        resolution: str,
        reason: str,
        published_revision_id: int | None = None,
    ) -> Escalation:
        changed = self._session.scalar(
            update(EscalationRow)
            .where(
                EscalationRow.id == escalation_id,
                EscalationRow.requirement_id == requirement_id,
                EscalationRow.state == 'open',
            )
            .values(
                state='closed',
                closed_at=utc_now(),
                closed_by_user_id=actor.id,
                closed_by_name=actor.username,
                resolution=resolution,
                resolution_reason=reason,
                published_revision_id=published_revision_id,
            )
            .returning(EscalationRow.id)
        )
        if changed is None:
            raise Conflict('Эскалация уже завершена')
        result = self.get(requirement_id, escalation_id)
        assert result is not None
        return result
