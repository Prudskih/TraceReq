"""Чтение согласований ограничено членством в проекте и принадлежностью требования."""

from dataclasses import replace

from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import (
    ConfigureApproval,
    OpenApprovalRound,
    PreviewBatchApproval,
    RecordApprovalDecision,
    RecordBatchApprovalDecision,
    ReviewProposal,
)
from tracereq.application.ports import UnitOfWork
from tracereq.application.publication import publish_revision, require_current_base
from tracereq.domain.access import Permission, ProjectRole
from tracereq.domain.approvals import (
    ApprovalBatchItem,
    ApprovalBatchPreview,
    ApprovalConfiguration,
    ApprovalRound,
    ApprovalRoundDetails,
    ProposalReview,
    ReviewAction,
    have_same_approval_settings,
    round_outcome,
)
from tracereq.domain.entities import Requirement
from tracereq.domain.errors import Conflict, Forbidden, InvalidInput, NotFound
from tracereq.domain.identity import User
from tracereq.domain.revisions import RequirementProposal, RequirementRevision


class ApprovalService:
    def __init__(self, uow: UnitOfWork, access: AuthorizationService) -> None:
        self._uow = uow
        self._access = access

    def _locked_requirement(self, project_id: int, requirement_id: int) -> Requirement:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        self._uow.requirements.lock(project_id, requirement_id)
        requirement = self._uow.requirements.get(project_id, requirement_id)
        assert requirement is not None
        return requirement

    def _proposal(self, requirement_id: int, proposal_id: int) -> RequirementProposal:
        proposal = self._uow.revisions.proposal(requirement_id, proposal_id)
        if proposal is None:
            raise NotFound('Proposal not found')
        return proposal

    def _head(self, proposal: RequirementProposal) -> RequirementRevision:
        if proposal.head_revision_id is None:
            raise Conflict('У предложения нет редакции')
        revision = self._uow.revisions.revision(proposal.requirement_id, proposal.head_revision_id)
        assert revision is not None
        return revision

    def _eligible(self, requirement: Requirement, revision: RequirementRevision) -> list[User]:
        source_ids = {item['user_id'] for item in revision.content.get('sources', [])}
        result = []
        for member in self._uow.memberships.list_members(requirement.project_id):
            owner_source = (
                ProjectRole.PRODUCT_OWNER in member.roles and member.user.id in source_ids
            )
            stakeholder = ProjectRole.EXTERNAL_STAKEHOLDER in member.roles
            if owner_source or (requirement.creator_role != 'product_owner' and stakeholder):
                result.append(member.user)
        return result

    def candidates(self, project_id: int, requirement_id: int, proposal_id: int) -> list[User]:
        self._require_requirement(project_id, requirement_id)
        requirement = self._uow.requirements.get(project_id, requirement_id)
        assert requirement is not None
        return self._eligible(requirement, self._head(self._proposal(requirement_id, proposal_id)))

    def _history(self, requirement_id: int, action: str, values: dict[str, object]) -> None:
        actor = self._access.actor
        self._uow.history.add(requirement_id, action, None, values, actor.username, actor.id)

    def _ensure_mutable(self, requirement_id: int, proposal: RequirementProposal) -> None:
        active = self._uow.approvals.active_round(requirement_id)
        if active and active.proposal_id == proposal.id:
            raise Conflict('Предложение зафиксировано до завершения раунда')
        if proposal.review_state == 'review_rejected':
            raise Conflict('После отклонения аналитиком требуется новая ветка')

    def configure(
        self, project_id: int, requirement_id: int, proposal_id: int, command: ConfigureApproval
    ) -> ApprovalConfiguration:
        requirement = self._locked_requirement(project_id, requirement_id)
        proposal = self._proposal(requirement_id, proposal_id)
        self._ensure_mutable(requirement_id, proposal)
        creator = proposal.created_by_user_id == self._access.actor.id
        admin = self._access.is_system_admin
        analyst = Permission.START_APPROVAL in self._access.permissions(project_id)
        if 'mode' in command.model_fields_set and not (creator or admin):
            raise Forbidden('Режим задаёт создатель предложения')
        if 'approver_ids' in command.model_fields_set and not (creator or analyst):
            raise Forbidden('Согласующих выбирает создатель или аналитик')
        previous = self._uow.approvals.configuration(proposal_id)
        if previous.version != command.expected_version:
            raise Conflict('Настройки согласования уже изменены')
        mode = command.mode if 'mode' in command.model_fields_set else previous.mode
        ids = command.approver_ids if command.approver_ids is not None else previous.approver_ids
        if not ids <= {user.id for user in self._eligible(requirement, self._head(proposal))}:
            raise InvalidInput('Состав согласующих не соответствует ролям и источникам редакции')
        saved = self._uow.approvals.save_configuration(
            proposal_id, command.expected_version, mode, ids
        )
        self._history(
            requirement_id,
            'APPROVAL_CONFIGURE',
            {
                'proposal_id': proposal_id,
                'mode': mode,
                'approver_ids': sorted(ids),
                'version': saved.version,
            },
        )
        self._uow.commit()
        return saved

    def review(
        self, project_id: int, requirement_id: int, proposal_id: int, command: ReviewProposal
    ) -> ProposalReview:
        self._access.require(project_id, Permission.REVIEW_REQUIREMENT)
        requirement = self._locked_requirement(project_id, requirement_id)
        proposal = self._proposal(requirement_id, proposal_id)
        self._ensure_mutable(requirement_id, proposal)
        if requirement.active_revision_id is not None:
            require_current_base(requirement, self._head(proposal))
            if proposal.review_state in {'change_review', 'change_escalated'}:
                raise Conflict('Используйте подтверждение или эскалацию изменения стейкхолдера')
        if proposal.head_revision_id != command.expected_revision_id:
            raise Conflict('Редакция уже изменена')
        if proposal.review_state not in {'draft', 'analyst_review'}:
            raise Conflict('Для повторного рассмотрения сохраните новую редакцию')
        review = self._uow.approvals.add_review(
            proposal_id,
            command.expected_revision_id,
            self._access.actor,
            command.action,
            command.comment.strip(),
        )
        state = {
            ReviewAction.ACCEPT: 'reviewed',
            ReviewAction.RETURN: 'returned',
            ReviewAction.REJECT: 'review_rejected',
        }[command.action]
        self._uow.revisions.set_review_state(proposal_id, command.expected_revision_id, state)
        self._history(
            requirement_id,
            'ANALYST_REVIEW',
            {
                'proposal_id': proposal_id,
                'revision_id': command.expected_revision_id,
                'review_id': review.id,
                'action': command.action,
                'comment': review.comment,
            },
        )
        self._uow.commit()
        return review

    def review_history(
        self, project_id: int, requirement_id: int, proposal_id: int
    ) -> list[ProposalReview]:
        self._require_requirement(project_id, requirement_id)
        self._proposal(requirement_id, proposal_id)
        return self._uow.approvals.reviews(proposal_id)

    def start(
        self, project_id: int, requirement_id: int, proposal_id: int, command: OpenApprovalRound
    ) -> ApprovalRound:
        self._access.require(project_id, Permission.START_APPROVAL)
        requirement = self._locked_requirement(project_id, requirement_id)
        proposal = self._proposal(requirement_id, proposal_id)
        if self._uow.approvals.active_round(requirement_id):
            raise Conflict('У требования уже есть открытый раунд')
        revision = self._head(proposal)
        require_current_base(requirement, revision)
        if proposal.review_state not in {'draft', 'reviewed', 'change_escalated'}:
            raise Conflict('Предложение ещё не рассмотрено или требует доработки')
        if (
            revision.editor_role
            if requirement.active_revision_id is not None
            else proposal.creator_role
        ) not in {'analyst', 'lead_analyst', 'system_admin'} and proposal.review_state not in {
            'reviewed',
            'change_escalated',
        }:
            raise Conflict('Требуется рассмотрение аналитиком')
        config = self._uow.approvals.configuration(proposal_id)
        if (
            revision.id != command.expected_revision_id
            or config.version != command.expected_configuration_version
        ):
            raise Conflict('Редакция или настройки согласования уже изменены')
        if config.mode is None or not config.approver_ids:
            raise InvalidInput(
                'Создатель должен выбрать режим; назначьте хотя бы одного согласующего'
            )
        eligible = {user.id: user for user in self._eligible(requirement, revision)}
        if not config.approver_ids <= eligible.keys():
            raise InvalidInput('Согласующие больше не соответствуют ролям или источникам редакции')
        round_ = self._uow.approvals.start_round(
            requirement_id,
            proposal_id,
            revision.id,
            config.mode,
            [eligible[user_id] for user_id in sorted(config.approver_ids)],
            self._access.actor,
        )
        self._uow.revisions.set_review_state(proposal_id, revision.id, 'in_approval')
        self._history(
            requirement_id,
            'APPROVAL_START',
            {
                'round_id': round_.id,
                'proposal_id': proposal_id,
                'revision_id': revision.id,
                'mode': config.mode,
                'approver_ids': sorted(config.approver_ids),
            },
        )
        self._uow.commit()
        return round_

    def _validate_decision(self, project_id: int, round_: ApprovalRound) -> None:
        self._access.require(project_id, Permission.DECIDE_APPROVAL)
        if self._access.actor.id not in {item.user_id for item in round_.approvers}:
            raise Forbidden('Вы не назначены согласующим этого раунда')
        if round_.state != 'open':
            raise Conflict('Раунд завершён')
        if any(
            item.user_id == self._access.actor.id
            for item in self._uow.approvals.decisions(round_.id)
        ):
            raise Conflict('Решение в этом раунде уже принято и неизменяемо')
        requirement = self._uow.requirements.get(project_id, round_.requirement_id)
        assert requirement is not None
        revision = self._uow.revisions.revision(round_.requirement_id, round_.revision_id)
        assert revision is not None
        require_current_base(requirement, revision)
        if self._access.actor.id not in {user.id for user in self._eligible(requirement, revision)}:
            raise Forbidden('Роль согласующего больше не соответствует редакции')

    def _record(
        self, project_id: int, round_: ApprovalRound, command: RecordApprovalDecision
    ) -> ApprovalRoundDetails:
        decision = self._uow.approvals.add_decision(
            round_.id, self._access.actor, command.action, command.comment.strip()
        )
        decisions = self._uow.approvals.decisions(round_.id)
        outcome = round_outcome(
            round_.mode, frozenset(item.user_id for item in round_.approvers), decisions
        )
        self._uow.approvals.advance_round(round_.id, round_.version, outcome)
        if outcome != 'open':
            self._uow.revisions.set_review_state(round_.proposal_id, round_.revision_id, outcome)
        if outcome == 'approved':
            revision = self._uow.revisions.revision(round_.requirement_id, round_.revision_id)
            assert revision is not None
            requirement = self._uow.requirements.get(project_id, round_.requirement_id)
            assert requirement is not None
            publish_revision(self._uow, requirement, revision, self._access.actor)
        self._history(
            round_.requirement_id,
            'APPROVAL_DECISION',
            {
                'round_id': round_.id,
                'revision_id': round_.revision_id,
                'decision_id': decision.id,
                'action': decision.action,
                'comment': decision.comment,
                'outcome': outcome,
            },
        )
        result = self._uow.approvals.get_round(round_.requirement_id, round_.id)
        assert result is not None
        return ApprovalRoundDetails(result, tuple(decisions))

    def decide(
        self, project_id: int, requirement_id: int, round_id: int, command: RecordApprovalDecision
    ) -> ApprovalRoundDetails:
        self._locked_requirement(project_id, requirement_id)
        round_ = self._uow.approvals.get_round(requirement_id, round_id)
        if round_ is None:
            raise NotFound('Approval round not found')
        self._validate_decision(project_id, round_)
        result = self._record(project_id, round_, command)
        self._uow.commit()
        return result

    def preview_batch(self, project_id: int, command: PreviewBatchApproval) -> ApprovalBatchPreview:
        self._access.require(project_id, Permission.DECIDE_APPROVAL)
        items = []
        for requirement_id in sorted(command.requirement_ids):
            requirement = self._uow.requirements.get(project_id, requirement_id)
            if requirement is None:
                raise NotFound('Requirement not found')
            round_ = self._uow.approvals.active_round(requirement_id)
            if round_ is None:
                items.append(
                    ApprovalBatchItem(
                        requirement_id,
                        requirement.title,
                        None,
                        None,
                        'Нет открытого раунда согласования',
                    )
                )
                continue
            revision = self._uow.revisions.revision(requirement_id, round_.revision_id)
            assert revision is not None
            problem = None
            try:
                self._validate_decision(project_id, round_)
            except (Forbidden, Conflict) as error:
                problem = str(error)
            items.append(
                ApprovalBatchItem(
                    requirement_id, str(revision.content['title']), round_, revision.number, problem
                )
            )
        rounds = [item.round for item in items if item.round is not None]
        same = have_same_approval_settings(rounds)
        if not same and rounds:
            reference = rounds[0]
            for index, item in enumerate(items):
                if item.round is None:
                    continue
                differences = []
                if item.round.mode != reference.mode:
                    differences.append('режим согласования')
                if {user.user_id for user in item.round.approvers} != {
                    user.user_id for user in reference.approvers
                }:
                    differences.append('состав согласующих')
                if differences:
                    reason = f'От требования #{reference.requirement_id} отличается {" и ".join(differences)}'
                    items[index] = replace(
                        item, problem=f'{item.problem}. {reason}' if item.problem else reason
                    )
        return ApprovalBatchPreview(
            tuple(items),
            same and all(item.problem is None for item in items),
            rounds[0].mode if same else None,
            rounds[0].approvers if same else (),
        )

    def decide_batch(
        self, project_id: int, command: RecordBatchApprovalDecision
    ) -> list[ApprovalRoundDetails]:
        self._access.require(project_id, Permission.DECIDE_APPROVAL)
        located = {
            round_id: self._uow.approvals.locate_round(round_id) for round_id in command.round_ids
        }
        if None in located.values():
            raise NotFound('Approval round not found')
        for requirement_id in sorted({item for item in located.values() if item is not None}):
            self._locked_requirement(project_id, requirement_id)
        rounds = []
        for round_id, located_requirement_id in sorted(located.items()):
            assert located_requirement_id is not None
            round_ = self._uow.approvals.get_round(located_requirement_id, round_id)
            assert round_ is not None
            self._validate_decision(project_id, round_)
            rounds.append(round_)
        if len({item.requirement_id for item in rounds}) != len(
            rounds
        ) or not have_same_approval_settings(rounds):
            raise InvalidInput('Выберите разные требования с одинаковыми согласующими и режимом')
        results = [self._record(project_id, round_, command) for round_ in rounds]
        self._uow.commit()
        return results

    def _require_requirement(self, project_id: int, requirement_id: int) -> None:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        if self._uow.requirements.get(project_id, requirement_id) is None:
            raise NotFound('Requirement not found')

    def configuration(
        self, project_id: int, requirement_id: int, proposal_id: int
    ) -> ApprovalConfiguration:
        self._require_requirement(project_id, requirement_id)
        if self._uow.revisions.proposal(requirement_id, proposal_id) is None:
            raise NotFound('Proposal not found')
        return self._uow.approvals.configuration(proposal_id)

    def rounds(
        self, project_id: int, requirement_id: int, limit: int, before_id: int | None
    ) -> list[ApprovalRound]:
        self._require_requirement(project_id, requirement_id)
        return self._uow.approvals.rounds(requirement_id, limit, before_id)

    def details(self, project_id: int, requirement_id: int, round_id: int) -> ApprovalRoundDetails:
        self._require_requirement(project_id, requirement_id)
        round_ = self._uow.approvals.get_round(requirement_id, round_id)
        if round_ is None:
            raise NotFound('Approval round not found')
        return ApprovalRoundDetails(round_, tuple(self._uow.approvals.decisions(round_id)))
