"""Явные выходные контракты HTTP API."""

from datetime import UTC, datetime
from email.utils import format_datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, field_serializer

from tracereq.domain.access import Permission, ProjectRole
from tracereq.domain.entities import RequirementDetails


class OutputModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ProjectOutput(OutputModel):
    id: int
    name: str
    description: str
    created_at: datetime | None
    permissions: frozenset[Permission] = frozenset()
    roles: frozenset[ProjectRole] = frozenset()

    @field_serializer('created_at')
    def serialize_date(self, value: datetime | None) -> str | None:
        return format_datetime(value.replace(tzinfo=UTC), usegmt=True) if value else None


class RequirementArchiveOutput(OutputModel):
    id: int
    title: str
    archived_at: datetime | None
    archive_delete_at: datetime | None
    archived_by_user_id: int | None

    @field_serializer('archived_at', 'archive_delete_at')
    def serialize_archive_date(self, value: datetime | None) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None


class ArchivedRequirementOutput(RequirementArchiveOutput):
    can_restore: bool = False


class RequirementOutput(OutputModel):
    id: int
    project_id: int
    title: str
    description: str
    requirement_type: str
    status: str
    priority: str
    requirement_type_id: int | None
    priority_id: int | None
    status_id: int | None
    sources: list['RequirementSourceOutput']
    creator_role: str
    primary_proposal_id: int | None
    active_revision_id: int | None
    has_open_escalation: bool
    source: str
    author: str
    author_user_id: int | None
    created_at: datetime | None
    updated_at: datetime | None


class LinkOutput(OutputModel):
    id: int
    source_requirement_id: int
    target_requirement_id: int
    link_type: str
    link_type_id: int | None
    is_symmetric: bool


class RequirementDetailsOutput(RequirementOutput):
    outgoing_links: list[LinkOutput]
    incoming_links: list[LinkOutput]
    requires_my_decision: bool = False

    @classmethod
    def from_details(cls, details: RequirementDetails) -> 'RequirementDetailsOutput':
        return cls(
            **RequirementOutput.model_validate(details.requirement).model_dump(),
            outgoing_links=[LinkOutput.model_validate(link) for link in details.outgoing_links],
            incoming_links=[LinkOutput.model_validate(link) for link in details.incoming_links],
        )


class HistoryOutput(OutputModel):
    id: int
    requirement_id: int
    changed_by: str | None
    changed_by_user_id: int | None
    changed_at: datetime | None
    change_type: str | None
    old_values: dict[str, Any] | None
    new_values: dict[str, Any] | None


class MatrixOutput(BaseModel):
    requirements: list[RequirementOutput]
    matrix: dict[int, dict[int, str]]
    links: list[LinkOutput]


class MessageOutput(BaseModel):
    message: str


class ErrorOutput(BaseModel):
    error: str


class UserOutput(OutputModel):
    id: int
    username: str
    display_name: str | None = None


class ProjectMemberOutput(OutputModel):
    user: UserOutput
    roles: frozenset[ProjectRole]


class UserCreationAccessOutput(UserOutput):
    can_create_projects: bool


class CommentOutput(OutputModel):
    id: int
    requirement_id: int
    author_user_id: int
    author_name: str
    text: str
    created_at: datetime


class RequirementSourceOutput(OutputModel):
    user_id: int
    username: str


class CommentPageOutput(OutputModel):
    items: list[CommentOutput]
    next_before_id: int | None
