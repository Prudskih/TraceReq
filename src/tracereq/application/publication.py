"""Публикация снимка и автоматическое завершение эскалации в общей транзакции."""

from tracereq.application.ports import UnitOfWork
from tracereq.application.requirement_content import projection
from tracereq.domain.entities import Requirement
from tracereq.domain.errors import Conflict
from tracereq.domain.identity import User
from tracereq.domain.revisions import RequirementRevision


def require_current_base(requirement: Requirement, revision: RequirementRevision) -> None:
    if revision.id == requirement.active_revision_id:
        raise Conflict('Редакция уже является действующей; сначала подготовьте изменение')
    if revision.base_active_revision_id != requirement.active_revision_id:
        raise Conflict(
            'Действующая редакция изменилась. Создайте новую ветку от актуальной редакции'
        )


def publish_revision(
    uow: UnitOfWork, requirement: Requirement, revision: RequirementRevision, actor: User
) -> None:
    """Вызывается после блокировки требования и проверки основания публикации."""
    require_current_base(requirement, revision)
    if uow.approvals.active_round(requirement.id) is not None:
        raise Conflict('Нельзя заменить действующую редакцию при открытом раунде')
    uow.requirements.update(
        requirement.project_id,
        requirement.id,
        projection(revision.content) | {'active_revision_id': revision.id},
    )
    escalation = uow.escalations.active(requirement.id)
    if escalation is not None:
        uow.escalations.close(
            requirement.id,
            escalation.id,
            actor,
            'published',
            'Опубликована новая редакция',
            revision.id,
        )
        uow.history.add(
            requirement.id,
            'ESCALATION_CLOSE',
            None,
            {'escalation_id': escalation.id, 'resolution': 'published', 'revision_id': revision.id},
            actor.username,
            actor.id,
        )
    uow.history.add(
        requirement.id,
        'REVISION_PUBLISH',
        None,
        {'previous_revision_id': requirement.active_revision_id, 'revision_id': revision.id},
        actor.username,
        actor.id,
    )
