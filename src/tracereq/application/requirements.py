"""Требования и их история изменяются в одной транзакции."""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime

from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import (
    CreateRequirement,
    StartRequirementProposal,
    UpdateRequirement,
)
from tracereq.application.ports import UnitOfWork
from tracereq.application.publication import require_current_base
from tracereq.application.requirement_archive import stage_requirement_deletion
from tracereq.application.requirement_content import build_content, projection
from tracereq.domain.access import Permission
from tracereq.domain.changes import permits_direct_confirmation
from tracereq.domain.entities import HistoryEntry, Link, Requirement, RequirementDetails
from tracereq.domain.errors import Conflict, Forbidden, InvalidInput, NotFound
from tracereq.domain.revisions import RequirementProposal, RequirementRevision

logger = logging.getLogger(__name__)


class RequirementService:
    def __init__(self, uow: UnitOfWork, access: AuthorizationService) -> None:
        self._uow = uow
        self._access = access
        self._actor = access.actor

    def get(self, project_id: int, requirement_id: int) -> Requirement:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        requirement = self._uow.requirements.get(project_id, requirement_id)
        if requirement is None:
            raise NotFound('Requirement not found')
        return requirement

    def list_with_links(self, project_id: int) -> list[RequirementDetails]:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        if self._uow.projects.get(project_id) is None:
            raise NotFound('Project not found')
        requirements = self._uow.requirements.list(project_id)
        outgoing: dict[int, list[Link]] = {}
        incoming: dict[int, list[Link]] = {}
        for link in self._uow.links.list_for_project(project_id):
            outgoing.setdefault(link.source_requirement_id, []).append(link)
            incoming.setdefault(link.target_requirement_id, []).append(link)
        return [
            RequirementDetails(item, outgoing.get(item.id, []), incoming.get(item.id, []))
            for item in requirements
        ]

    def page(
        self,
        project_id: int,
        limit: int,
        offset: int,
        filters: dict[str, int],
        search: str,
        pending_decision: bool = False,
    ) -> tuple[list[RequirementDetails], int]:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        if pending_decision:
            if Permission.DECIDE_APPROVAL not in self._access.permissions(project_id):
                return [], 0
            filters = filters | {'pending_user_id': self._actor.id}
        requirements, total = self._uow.requirements.page(
            project_id, limit, offset, filters, search
        )
        outgoing: dict[int, list[Link]] = {}
        incoming: dict[int, list[Link]] = {}
        for link in self._uow.links.list_for_requirements([item.id for item in requirements]):
            outgoing.setdefault(link.source_requirement_id, []).append(link)
            incoming.setdefault(link.target_requirement_id, []).append(link)
        return [
            RequirementDetails(item, outgoing.get(item.id, []), incoming.get(item.id, []))
            for item in requirements
        ], total

    def summary(
        self,
        project_id: int,
        filters: dict[str, int],
        search: str,
        pending_decision: bool = False,
    ) -> dict:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        can_decide = Permission.DECIDE_APPROVAL in self._access.permissions(project_id)
        pending_filter = {'pending_user_id': self._actor.id}
        counts = (
            {}
            if pending_decision and not can_decide
            else self._uow.requirements.type_counts(
                project_id, filters | (pending_filter if pending_decision else {}), search
            )
        )
        pending = (
            self._uow.requirements.type_counts(project_id, pending_filter, '') if can_decide else {}
        )
        return {
            'total': sum(counts.values()),
            'types': counts,
            'pending_count': sum(pending.values()),
        }

    def pending_ids(self, project_id: int, requirement_ids: Sequence[int]) -> set[int]:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        if Permission.DECIDE_APPROVAL not in self._access.permissions(project_id):
            return set()
        return self._uow.requirements.pending_ids(project_id, self._actor.id, requirement_ids)

    def details(self, project_id: int, requirement_id: int) -> RequirementDetails:
        requirement = self.get(project_id, requirement_id)
        links = self._uow.links.list_for_requirements([requirement_id])
        return RequirementDetails(
            requirement,
            [link for link in links if link.source_requirement_id == requirement_id],
            [link for link in links if link.target_requirement_id == requirement_id],
        )

    def create(self, project_id: int, command: CreateRequirement) -> Requirement:
        requirement = self.stage_create(project_id, command)
        self._uow.commit()
        return requirement

    def _creation_role(self, project_id: int, selected: str | None) -> str:
        roles = self._access.creation_roles(project_id)
        if not roles:
            raise Forbidden('Недостаточно прав для создания предложения')
        if selected is None:
            if len(roles) != 1:
                raise InvalidInput('Выберите одну из своих ролей для создания предложения')
            return roles[0]
        if selected not in roles:
            raise Forbidden('Выбранная роль не назначена пользователю')
        return selected

    def stage_create(self, project_id: int, command: CreateRequirement) -> Requirement:
        """Подготовить создание в общей транзакции, включая пакетный импорт."""
        role = self._creation_role(project_id, command.creator_role)
        content = build_content(self._uow, project_id, command)
        fields = projection(content) | {
            'author': self._actor.username,
            'author_user_id': self._actor.id,
            'creator_role': role,
        }
        requirement = self._uow.requirements.add(project_id, fields)
        proposal = self._uow.revisions.start(requirement.id, None, self._actor, role)
        self._uow.revisions.append(
            proposal,
            None,
            self._actor,
            content,
            editor_role=role,
            review_state='analyst_review'
            if role in {'external_stakeholder', 'product_owner'}
            else 'draft',
        )
        requirement = self._uow.requirements.update(
            project_id, requirement.id, {'primary_proposal_id': proposal.id}
        )
        self._uow.history.add(
            requirement.id,
            'CREATE',
            None,
            requirement.snapshot(),
            self._actor.username,
            self._actor.id,
        )
        return requirement

    def update(
        self,
        project_id: int,
        requirement_id: int,
        command: UpdateRequirement,
    ) -> Requirement:
        requirement = self.get(project_id, requirement_id)
        if requirement.primary_proposal_id is None:
            raise InvalidInput('У требования нет предлагаемой ветки')
        self.save_proposal(project_id, requirement_id, requirement.primary_proposal_id, command)
        return self.get(project_id, requirement_id)

    def _require_edit(self, project_id: int, requirement: Requirement) -> None:
        permissions = self._access.permissions(project_id)
        if Permission.EDIT_REQUIREMENT in permissions:
            return
        if (
            Permission.SUGGEST_REQUIREMENT in permissions
            and requirement.creator_role == 'external_stakeholder'
            and requirement.author_user_id == self._actor.id
        ):
            return
        raise Forbidden('Недостаточно прав для редактирования предложения')

    def proposals(self, project_id: int, requirement_id: int) -> list[RequirementProposal]:
        self.get(project_id, requirement_id)
        return self._uow.revisions.proposals(requirement_id)

    def revision(
        self, project_id: int, requirement_id: int, revision_id: int
    ) -> RequirementRevision:
        self.get(project_id, requirement_id)
        revision = self._uow.revisions.revision(requirement_id, revision_id)
        if revision is None:
            raise NotFound('Revision not found')
        return revision

    def revisions(
        self, project_id: int, requirement_id: int, limit: int, before_id: int | None
    ) -> list[RequirementRevision]:
        self.get(project_id, requirement_id)
        return self._uow.revisions.page(requirement_id, limit, before_id)

    def start_proposal(
        self, project_id: int, requirement_id: int, command: StartRequirementProposal
    ) -> RequirementProposal:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        self._uow.requirements.lock(project_id, requirement_id)
        requirement = self.get(project_id, requirement_id)
        self._require_edit(project_id, requirement)
        role = self._creation_role(project_id, command.creator_role)
        base = self.revision(project_id, requirement_id, command.base_revision_id)
        if requirement.active_revision_id is not None and base.id != requirement.active_revision_id:
            raise Conflict('Новую ветку изменения нужно создать от действующей редакции')
        proposal = self._uow.revisions.start(requirement_id, base.id, self._actor, role)
        revision = self._uow.revisions.append(
            proposal,
            None,
            self._actor,
            base.content,
            editor_role=role,
            base_active_revision_id=requirement.active_revision_id,
            review_state=self._review_state(requirement, role),
        )
        self._uow.history.add(
            requirement_id,
            'PROPOSAL_CREATE',
            None,
            {'proposal_id': proposal.id, 'revision_id': revision.id},
            self._actor.username,
            self._actor.id,
        )
        self._uow.commit()
        result = self._uow.revisions.proposal(requirement_id, proposal.id)
        assert result is not None
        return result

    def save_proposal(
        self, project_id: int, requirement_id: int, proposal_id: int, command: UpdateRequirement
    ) -> RequirementRevision:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        self._uow.requirements.lock(project_id, requirement_id)
        requirement = self.get(project_id, requirement_id)
        self._require_edit(project_id, requirement)
        proposal = self._uow.revisions.proposal(requirement_id, proposal_id)
        if proposal is None:
            raise NotFound('Proposal not found')
        active = self._uow.approvals.active_round(requirement_id)
        if active is not None and active.proposal_id == proposal_id:
            raise Conflict('Редакция зафиксирована до завершения согласования')
        if proposal.review_state == 'review_rejected':
            raise Conflict('Предложение отклонено аналитиком. Создайте новую ветку')
        if command.expected_revision_id is None:
            raise InvalidInput('Для сохранения требуется expected_revision_id')
        assert proposal.head_revision_id is not None
        previous = self.revision(project_id, requirement_id, proposal.head_revision_id)
        if previous.id != requirement.active_revision_id:
            require_current_base(requirement, previous)
        roles = self.editing_roles(project_id, requirement_id)
        role: str | None = command.editor_role
        if role is None:
            if len(roles) != 1:
                raise InvalidInput('Выберите роль для сохранения изменения')
            role = roles[0]
        if role not in roles:
            raise Forbidden('Эта роль не разрешает редактировать данное требование')
        content = build_content(self._uow, project_id, command, previous.content)
        revision = self._uow.revisions.append(
            proposal,
            command.expected_revision_id,
            self._actor,
            content,
            editor_role=role,
            base_active_revision_id=requirement.active_revision_id,
            review_state=self._review_state(
                requirement,
                role if requirement.active_revision_id is not None else proposal.creator_role,
            ),
        )
        if (
            requirement.active_revision_id is None
            and requirement.primary_proposal_id == proposal.id
        ):
            self._uow.requirements.update(project_id, requirement_id, projection(content))
        self._uow.history.add(
            requirement_id,
            'UPDATE',
            previous.content
            | {
                'proposal_id': proposal.id,
                'revision_id': previous.id,
                'editor_role': previous.editor_role,
                'base_active_revision_id': previous.base_active_revision_id,
            },
            content
            | {
                'proposal_id': proposal.id,
                'revision_id': revision.id,
                'editor_role': revision.editor_role,
                'base_active_revision_id': revision.base_active_revision_id,
            },
            self._actor.username,
            self._actor.id,
        )
        self._uow.commit()
        return revision

    def editing_roles(self, project_id: int, requirement_id: int) -> list[str]:
        requirement = self.get(project_id, requirement_id)
        own_stakeholder = (
            requirement.creator_role == 'external_stakeholder'
            and requirement.author_user_id == self._actor.id
        )
        return [
            role
            for role in self._access.creation_roles(project_id)
            if role in {'analyst', 'lead_analyst', 'system_admin'}
            or (role == 'external_stakeholder' and own_stakeholder)
        ]

    def _review_state(self, requirement: Requirement, role: str) -> str:
        if requirement.active_revision_id is not None and permits_direct_confirmation(
            requirement_creator_role=requirement.creator_role,
            requirement_author_user_id=requirement.author_user_id,
            revision_editor_user_id=self._actor.id,
            revision_editor_role=role,
        ):
            return 'change_review'
        return 'analyst_review' if role in {'external_stakeholder', 'product_owner'} else 'draft'

    def source_candidates(self, project_id: int) -> list[dict[str, int | str]]:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        return [
            {'user_id': member.user.id, 'username': member.user.username}
            for member in self._uow.memberships.list_members(project_id)
        ]

    def creation_roles(self, project_id: int) -> list[str]:
        return self._access.creation_roles(project_id)

    def archive_page(
        self, project_id: int, limit: int, offset: int
    ) -> tuple[list[Requirement], int]:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        return self._uow.requirements.page(project_id, limit, offset, {}, '', archived=True)

    def can_restore(self, requirement: Requirement) -> bool:
        return self._access.is_system_admin or requirement.author_user_id == self._actor.id

    def _lock_for_archive(self, project_id: int, requirement_id: int) -> Requirement:
        self._uow.requirements.lock(project_id, requirement_id, include_archived=True)
        requirement = self._uow.requirements.get(project_id, requirement_id, include_archived=True)
        assert requirement is not None
        return requirement

    def archive(self, project_id: int, requirement_id: int) -> Requirement:
        self._access.require(project_id, Permission.ARCHIVE_REQUIREMENT)
        requirement = self._lock_for_archive(project_id, requirement_id)
        if requirement.archived_at is not None:
            return requirement
        archived_at = datetime.now(UTC).replace(tzinfo=None)
        return self._change_archive(project_id, requirement, archived_at)

    def restore(self, project_id: int, requirement_id: int) -> Requirement:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        requirement = self._lock_for_archive(project_id, requirement_id)
        if not self.can_restore(requirement):
            raise Forbidden('Восстановить требование может его автор или системный администратор')
        if requirement.archived_at is None:
            return requirement
        return self._change_archive(project_id, requirement, None)

    def _change_archive(
        self, project_id: int, requirement: Requirement, archived_at: datetime | None
    ) -> Requirement:
        result = self._uow.requirements.update(
            project_id,
            requirement.id,
            {
                'archived_at': archived_at,
                'archived_by_user_id': self._actor.id if archived_at is not None else None,
            },
        )
        self._uow.history.add(
            requirement.id,
            'ARCHIVE' if archived_at is not None else 'RESTORE',
            {
                'archived_at': requirement.archived_at.isoformat()
                if requirement.archived_at
                else None
            },
            {'archived_at': archived_at.isoformat() if archived_at else None},
            self._actor.username,
            self._actor.id,
        )
        self._uow.commit()
        return result

    def delete(self, project_id: int, requirement_id: int) -> None:
        self._access.require(project_id, Permission.DELETE_REQUIREMENT)
        self._uow.requirements.lock(project_id, requirement_id, include_archived=True)
        stage_requirement_deletion(self._uow, requirement_id)
        self._uow.commit()
        logger.info('Deleted requirement %s; actor_id=%s', requirement_id, self._actor.id)

    def history(self, project_id: int, requirement_id: int) -> list[HistoryEntry]:
        self.get(project_id, requirement_id)
        return self._uow.history.list(requirement_id)
