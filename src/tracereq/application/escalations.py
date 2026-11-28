"""Эскалация не изменяет действующую редакцию и не отменяет открытый раунд."""

from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import CloseEscalation, EscalateRequirement
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.entities import Requirement
from tracereq.domain.errors import Conflict, Forbidden, NotFound
from tracereq.domain.escalations import Escalation, EscalationStatus
from tracereq.domain.identity import User


def stage_escalation(
    uow: UnitOfWork,
    requirement: Requirement,
    actor: User,
    reason: str,
    target_revision_id: int | None,
    reuse_active: bool = False,
) -> Escalation:
    active = uow.escalations.active(requirement.id)
    if active is not None and not reuse_active:
        raise Conflict('У требования уже есть открытая эскалация')
    if (
        target_revision_id is not None
        and uow.revisions.revision(requirement.id, target_revision_id) is None
    ):
        raise NotFound('Revision not found')
    escalation = active or uow.escalations.open(
        requirement.id, requirement.active_revision_id, target_revision_id, actor, reason
    )
    uow.history.add(
        requirement.id,
        'ESCALATION_DISCUSS' if active else 'ESCALATION_OPEN',
        None,
        {
            'escalation_id': escalation.id,
            'target_revision_id': target_revision_id,
            'reason': reason,
        },
        actor.username,
        actor.id,
    )
    return escalation


class EscalationService:
    def __init__(self, uow: UnitOfWork, access: AuthorizationService) -> None:
        self._uow = uow
        self._access = access

    def _requirement(self, project_id: int, requirement_id: int, lock: bool = False) -> Requirement:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        if lock:
            self._uow.requirements.lock(project_id, requirement_id)
        requirement = self._uow.requirements.get(project_id, requirement_id)
        if requirement is None:
            raise NotFound('Requirement not found')
        return requirement

    def list(
        self, project_id: int, requirement_id: int, limit: int, before_id: int | None
    ) -> list[Escalation]:
        self._requirement(project_id, requirement_id)
        return self._uow.escalations.page(requirement_id, limit, before_id)

    def open(
        self, project_id: int, requirement_id: int, command: EscalateRequirement
    ) -> Escalation:
        self._access.require(project_id, Permission.ESCALATE_REQUIREMENT)
        requirement = self._requirement(project_id, requirement_id, lock=True)
        escalation = stage_escalation(
            self._uow, requirement, self._access.actor, command.reason, command.target_revision_id
        )
        self._uow.commit()
        return escalation

    def can_close(self, project_id: int, requirement: Requirement, escalation: Escalation) -> bool:
        if Permission.CLOSE_ESCALATION not in self._access.permissions(project_id):
            return False
        return self._access.is_system_admin or self._access.actor.id in (
            {requirement.author_user_id, escalation.initiator_user_id}
            | {item.user_id for item in requirement.sources}
        )

    def status(self, project_id: int, requirement_id: int) -> EscalationStatus:
        requirement = self._requirement(project_id, requirement_id)
        active = self._uow.escalations.active(requirement_id)
        return EscalationStatus(
            active,
            bool(active and self.can_close(project_id, requirement, active)),
            active is None
            and Permission.ESCALATE_REQUIREMENT in self._access.permissions(project_id),
        )

    def close(
        self, project_id: int, requirement_id: int, escalation_id: int, command: CloseEscalation
    ) -> Escalation:
        self._access.require(project_id, Permission.CLOSE_ESCALATION)
        requirement = self._requirement(project_id, requirement_id, lock=True)
        escalation = self._uow.escalations.get(requirement_id, escalation_id)
        if escalation is None:
            raise NotFound('Escalation not found')
        if not self.can_close(project_id, requirement, escalation):
            raise Forbidden(
                'Завершить эскалацию может автор, источник или инициатор с ролью владельца либо стейкхолдера'
            )
        result = self._uow.escalations.close(
            requirement_id, escalation_id, self._access.actor, 'unchanged', command.reason
        )
        self._uow.history.add(
            requirement_id,
            'ESCALATION_CLOSE',
            None,
            {'escalation_id': escalation_id, 'resolution': 'unchanged', 'reason': command.reason},
            self._access.actor.username,
            self._access.actor.id,
        )
        self._uow.commit()
        return result
