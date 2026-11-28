"""Типизированные входные данные сценариев; не зависят от FastAPI."""

from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StrictBool,
    StringConstraints,
    model_validator,
)

from tracereq.domain.access import ProjectRole
from tracereq.domain.approvals import ApprovalAction, ApprovalMode, ReviewAction
from tracereq.domain.enums import LinkType, Priority, RequirementStatus, RequirementType

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
CreationRole = ProjectRole | Literal['system_admin']


class Command(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


class CreateProject(Command):
    name: Name
    description: str = Field(default='', max_length=1000)


class UpdateProject(Command):
    name: Name | None = None
    description: str | None = Field(default=None, max_length=1000)

    @model_validator(mode='after')
    def reject_explicit_null(self) -> Self:
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f'{field} cannot be null')
        return self


class CreateRequirement(Command):
    title: Title
    requirement_type: RequirementType | None = None
    requirement_type_id: int | None = Field(default=None, gt=0)
    status_id: int | None = Field(default=None, gt=0)
    priority_id: int | None = Field(default=None, gt=0)
    source_user_ids: frozenset[int] = frozenset()
    creator_role: CreationRole | None = None
    description: str = ''
    status: RequirementStatus = RequirementStatus.DRAFT
    priority: Priority = Priority.MEDIUM

    @model_validator(mode='after')
    def validate_catalog_selection(self) -> Self:
        if self.requirement_type is None and self.requirement_type_id is None:
            raise ValueError('requirement_type or requirement_type_id is required')
        for field in ('requirement_type', 'status', 'priority'):
            if field in self.model_fields_set and f'{field}_id' in self.model_fields_set:
                raise ValueError(f'Specify only one selector for {field}')
        if any(value <= 0 for value in self.source_user_ids):
            raise ValueError('Source user identifiers must be positive')
        return self


class UpdateRequirement(Command):
    editor_role: CreationRole | None = None
    title: Title | None = None
    description: str | None = None
    requirement_type: RequirementType | None = None
    status: RequirementStatus | None = None
    priority: Priority | None = None
    requirement_type_id: int | None = Field(default=None, gt=0)
    status_id: int | None = Field(default=None, gt=0)
    priority_id: int | None = Field(default=None, gt=0)
    source_user_ids: frozenset[int] | None = None
    expected_revision_id: int | None = Field(default=None, gt=0)

    @model_validator(mode='after')
    def reject_explicit_null(self) -> Self:
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f'{field} cannot be null')
        for field in ('requirement_type', 'status', 'priority'):
            if field in self.model_fields_set and f'{field}_id' in self.model_fields_set:
                raise ValueError(f'Specify only one selector for {field}')
        if self.source_user_ids is not None and any(value <= 0 for value in self.source_user_ids):
            raise ValueError('Source user identifiers must be positive')
        return self


class DeleteRequirement(Command):
    pass


class StartRequirementProposal(Command):
    base_revision_id: int = Field(gt=0)
    creator_role: CreationRole | None = None


class CreateLink(Command):
    source_id: int = Field(gt=0)
    target_id: int = Field(gt=0)
    link_type: LinkType | None = None
    link_type_id: PositiveInt | None = None

    @model_validator(mode='after')
    def require_type(self) -> Self:
        if (self.link_type is None) == (self.link_type_id is None):
            raise ValueError('Укажите один тип связи: link_type_id либо link_type')
        return self


class AddProjectMember(Command):
    user_id: int = Field(gt=0)
    roles: frozenset[ProjectRole] | None = None


class AssignProjectRoles(Command):
    roles: frozenset[ProjectRole]


class SetProjectCreationGrant(Command):
    allowed: StrictBool


class PublishComment(Command):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class CreateCatalogEntry(Command):
    name: Name
    short_label: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=12),
        ]
        | None
    ) = None
    color: Annotated[str, StringConstraints(pattern=r'^#[0-9a-fA-F]{6}$')] | None = None


class UpdateCatalogEntry(Command):
    name: Name | None = None
    is_active: StrictBool | None = None
    short_label: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=12),
        ]
        | None
    ) = None
    color: Annotated[str, StringConstraints(pattern=r'^#[0-9a-fA-F]{6}$')] | None = None

    @model_validator(mode='after')
    def reject_null(self) -> Self:
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f'{field} cannot be null')
        return self


class RecordApprovalDecision(Command):
    action: ApprovalAction
    comment: str = ''

    @model_validator(mode='after')
    def require_negative_comment(self) -> Self:
        if (
            self.action in {ApprovalAction.RETURN, ApprovalAction.REJECT}
            and not self.comment.strip()
        ):
            raise ValueError('Для возврата или отклонения требуется комментарий')
        return self


class ConfigureApproval(Command):
    expected_version: int = Field(ge=0)
    mode: ApprovalMode | None = None
    approver_ids: frozenset[PositiveInt] | None = None

    @model_validator(mode='after')
    def require_changes(self) -> Self:
        fields = self.model_fields_set - {'expected_version'}
        if not fields:
            raise ValueError('Укажите режим или состав согласующих')
        if any(getattr(self, field) is None for field in fields):
            raise ValueError('Настройки согласования не могут быть null')
        return self


class OpenApprovalRound(Command):
    expected_revision_id: PositiveInt
    expected_configuration_version: PositiveInt


class RecordBatchApprovalDecision(RecordApprovalDecision):
    round_ids: frozenset[PositiveInt] = Field(min_length=1)


class PreviewBatchApproval(Command):
    requirement_ids: frozenset[PositiveInt] = Field(min_length=1)


class ReviewProposal(Command):
    expected_revision_id: PositiveInt
    action: ReviewAction
    comment: str = ''

    @model_validator(mode='after')
    def require_comment(self) -> Self:
        if self.action != ReviewAction.ACCEPT and not self.comment.strip():
            raise ValueError('Для возврата или отклонения требуется комментарий')
        return self


class EscalateRequirement(Command):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    target_revision_id: PositiveInt | None = None


class CloseEscalation(Command):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class EscalateChange(Command):
    expected_revision_id: PositiveInt
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ConfirmChange(Command):
    expected_revision_id: PositiveInt
    comment: str = ''
