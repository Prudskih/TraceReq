"""Прямое подтверждение и эскалация изменения собственного требования стейкхолдера."""

from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import ConfirmChange, EscalateChange
from tracereq.application.escalations import stage_escalation
from tracereq.application.ports import UnitOfWork
from tracereq.application.publication import publish_revision, require_current_base
from tracereq.domain.access import Permission
from tracereq.domain.approvals import ProposalReview, ReviewAction
from tracereq.domain.changes import permits_direct_confirmation
from tracereq.domain.entities import Requirement
from tracereq.domain.errors import Conflict, NotFound
from tracereq.domain.escalations import Escalation
from tracereq.domain.revisions import RequirementProposal, RequirementRevision


class ChangeService:
    def __init__(self, uow: UnitOfWork, access: AuthorizationService) -> None:
        self._uow = uow
        self._access = access

    def _pending(
        self, project_id: int, requirement_id: int, proposal_id: int, revision_id: int
    ) -> tuple[Requirement, RequirementProposal, RequirementRevision]:
        self._access.require(project_id, Permission.REVIEW_REQUIREMENT)
        self._uow.requirements.lock(project_id, requirement_id)
        requirement = self._uow.requirements.get(project_id, requirement_id)
        assert requirement is not None
        proposal = self._uow.revisions.proposal(requirement_id, proposal_id)
        if proposal is None:
            raise NotFound('Proposal not found')
        if proposal.head_revision_id != revision_id:
            raise Conflict('Редакция предложения уже изменена')
        revision = self._uow.revisions.revision(requirement_id, revision_id)
        assert revision is not None
        require_current_base(requirement, revision)
        if requirement.active_revision_id is None or proposal.review_state != 'change_review':
            raise Conflict('Нет изменения стейкхолдера, ожидающего рассмотрения')
        if not permits_direct_confirmation(
            requirement_creator_role=requirement.creator_role,
            requirement_author_user_id=requirement.author_user_id,
            revision_editor_user_id=revision.editor_user_id,
            revision_editor_role=revision.editor_role,
        ):
            raise Conflict('Для этого изменения требуется повторное согласование')
        return requirement, proposal, revision

    def confirm(
        self, project_id: int, requirement_id: int, proposal_id: int, command: ConfirmChange
    ) -> ProposalReview:
        requirement, proposal, revision = self._pending(
            project_id, requirement_id, proposal_id, command.expected_revision_id
        )
        if self._uow.approvals.active_round(requirement_id):
            raise Conflict('Сначала завершите открытый раунд согласования')
        review = self._uow.approvals.add_review(
            proposal_id,
            revision.id,
            self._access.actor,
            ReviewAction.ACCEPT,
            command.comment.strip(),
        )
        publish_revision(self._uow, requirement, revision, self._access.actor)
        self._uow.revisions.set_review_state(proposal_id, revision.id, 'approved')
        self._uow.history.add(
            requirement_id,
            'CHANGE_CONFIRM',
            None,
            {
                'proposal_id': proposal_id,
                'revision_id': revision.id,
                'review_id': review.id,
                'comment': review.comment,
            },
            self._access.actor.username,
            self._access.actor.id,
        )
        self._uow.commit()
        return review

    def escalate(
        self, project_id: int, requirement_id: int, proposal_id: int, command: EscalateChange
    ) -> Escalation:
        requirement, proposal, revision = self._pending(
            project_id, requirement_id, proposal_id, command.expected_revision_id
        )
        escalation = stage_escalation(
            self._uow,
            requirement,
            self._access.actor,
            command.reason,
            revision.id,
            reuse_active=True,
        )
        self._uow.revisions.set_review_state(proposal_id, revision.id, 'change_escalated')
        self._uow.commit()
        return escalation
