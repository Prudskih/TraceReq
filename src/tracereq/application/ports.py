"""Контракты хранения и файловых адаптеров для прикладного слоя."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from tracereq.application.analysis_ports import AnalysisSettingsRepository
from tracereq.application.git_ports import GitRepositoryStore
from tracereq.application.jira_ports import JiraRepository
from tracereq.domain.access import Membership, ProjectMember, ProjectRole
from tracereq.domain.approvals import (
    ApprovalAction,
    ApprovalConfiguration,
    ApprovalDecision,
    ApprovalMode,
    ApprovalRound,
    ProposalReview,
    ReviewAction,
)
from tracereq.domain.catalogs import CatalogEntry, CatalogKind
from tracereq.domain.comments import CommentPage, RequirementComment
from tracereq.domain.entities import (
    HistoryEntry,
    Link,
    Project,
    Requirement,
)
from tracereq.domain.escalations import Escalation
from tracereq.domain.identity import LoginSession, User
from tracereq.domain.matrix import GraphNode, MatrixArea, MatrixSnapshot
from tracereq.domain.revisions import RequirementProposal, RequirementRevision


class UserRepository(Protocol):
    def list(self) -> list[User]: ...
    def get(self, user_id: int) -> User | None: ...
    def find(self, issuer: str, subject: str) -> User | None: ...
    def save(
        self, issuer: str, subject: str, username: str, display_name: str | None = None
    ) -> User: ...


class LoginSessionRepository(Protocol):
    def get(self, token_digest: str) -> LoginSession | None: ...
    def add(self, session: LoginSession) -> None: ...
    def delete(self, token_digest: str) -> None: ...
    def delete_expired(self) -> None: ...


class ProjectRepository(Protocol):
    def get(self, project_id: int) -> Project | None: ...
    def list_for_member(self, user_id: int) -> list[Project]: ...
    def list(self) -> list[Project]: ...
    def add(self, name: str, description: str) -> Project: ...
    def update(self, project_id: int, fields: dict[str, Any]) -> Project: ...
    def delete(self, project_id: int) -> None: ...


class RequirementRepository(Protocol):
    def graph_nodes(
        self,
        project_id: int,
        requirement_ids: Sequence[int] | None = None,
        limit: int | None = None,
        search: str = '',
    ) -> list[GraphNode]: ...
    def lock(
        self,
        project_id: int,
        requirement_id: int,
        *,
        include_archived: bool = False,
        touch_updated_at: bool = True,
    ) -> None: ...
    def page(
        self,
        project_id: int,
        limit: int,
        offset: int,
        filters: dict[str, int],
        search: str,
        *,
        archived: bool = False,
    ) -> tuple[list[Requirement], int]: ...
    def type_counts(
        self, project_id: int, filters: dict[str, int], search: str
    ) -> dict[int, int]: ...
    def pending_ids(
        self, project_id: int, user_id: int, requirement_ids: Sequence[int]
    ) -> set[int]: ...
    def get(
        self, project_id: int, requirement_id: int, *, include_archived: bool = False
    ) -> Requirement | None: ...
    def ids_for_project(self, project_id: int) -> list[int]: ...
    def expired_archive_ids(self, cutoff: datetime, limit: int) -> list[int]: ...
    def lock_expired_archive(self, requirement_id: int, cutoff: datetime) -> bool: ...
    def list(self, project_id: int) -> list[Requirement]: ...
    def add(self, project_id: int, fields: dict[str, Any]) -> Requirement: ...
    def update(
        self, project_id: int, requirement_id: int, fields: dict[str, Any]
    ) -> Requirement: ...
    def delete(self, requirement_id: int) -> None: ...
    def delete_for_project(self, project_id: int) -> None: ...


class LinkRepository(Protocol):
    def list_for_requirements(self, requirement_ids: Sequence[int]) -> list[Link]: ...
    def project_id(self, link_id: int) -> int | None: ...
    def get(self, link_id: int) -> Link | None: ...
    def list_for_project(self, project_id: int) -> list[Link]: ...
    def add(self, source_id: int, target_id: int, link_type: CatalogEntry) -> Link: ...
    def in_rectangle(self, row_ids: Sequence[int], column_ids: Sequence[int]) -> list[Link]: ...
    def delete(self, link_id: int) -> None: ...
    def delete_for_requirements(self, requirement_ids: Sequence[int]) -> None: ...


class HistoryRepository(Protocol):
    def list(self, requirement_id: int) -> list[HistoryEntry]: ...
    def add(
        self,
        requirement_id: int,
        change_type: str,
        old_values: dict[str, Any] | None,
        new_values: dict[str, Any] | None,
        changed_by: str | None,
        changed_by_user_id: int | None = None,
    ) -> None: ...
    def delete_for_requirements(self, requirement_ids: Sequence[int]) -> None: ...


class UnitOfWork(Protocol):
    analysis_settings: AnalysisSettingsRepository
    git: GitRepositoryStore
    jira: JiraRepository

    def read_snapshot(self) -> AbstractContextManager[None]:
        """Read across repositories in one snapshot after ending any prior transaction."""
        ...

    def matrix_area(
        self,
        project_id: int,
        row_offset: int,
        column_offset: int,
        size: int,
        row_type_id: int | None = None,
        column_type_id: int | None = None,
        group_by_type: bool = False,
    ) -> MatrixArea: ...
    def matrix_snapshot(self, project_id: int) -> AbstractContextManager[MatrixSnapshot]: ...

    escalations: EscalationRepository
    approvals: ApprovalRepository
    revisions: RevisionRepository
    catalogs: CatalogRepository
    comments: CommentRepository
    memberships: MembershipRepository
    project_creation_grants: ProjectCreationGrantRepository
    users: UserRepository
    login_sessions: LoginSessionRepository
    projects: ProjectRepository
    requirements: RequirementRepository
    links: LinkRepository
    history: HistoryRepository

    def commit(self) -> None: ...
    def rollback(self) -> None: ...


class MembershipRepository(Protocol):
    def get(self, project_id: int, user_id: int) -> Membership | None: ...
    def list_for_user(self, user_id: int) -> list[Membership]: ...
    def list_members(self, project_id: int) -> list[ProjectMember]: ...
    def add(self, project_id: int, user_id: int) -> None: ...
    def remove(self, project_id: int, user_id: int) -> None: ...
    def set_roles(self, project_id: int, user_id: int, roles: frozenset[ProjectRole]) -> None: ...


class ProjectCreationGrantRepository(Protocol):
    def allows(self, user_id: int) -> bool: ...
    def list_user_ids(self) -> set[int]: ...
    def set_allowed(self, user_id: int, allowed: bool) -> None: ...


class ReportExporter(Protocol):
    def export_matrix(self, matrix: MatrixSnapshot) -> ExportArtifact: ...


class ExportArtifact(Protocol):
    @property
    def path(self) -> Path: ...
    def close(self) -> None: ...


class CommentRepository(Protocol):
    def page(self, requirement_id: int, limit: int, before_id: int | None) -> CommentPage: ...
    def add(self, requirement_id: int, author: User, text: str) -> RequirementComment: ...


class CatalogRepository(Protocol):
    def entries(self, project_id: int, kind: CatalogKind) -> list[CatalogEntry]: ...
    def get(self, project_id: int, kind: CatalogKind, entry_id: int) -> CatalogEntry | None: ...
    def find(
        self, project_id: int, kind: CatalogKind, code_or_name: str
    ) -> CatalogEntry | None: ...
    def seed(self, project_id: int) -> None: ...
    def add(
        self,
        project_id: int,
        kind: CatalogKind,
        name: str,
        short_label: str | None = None,
        color: str | None = None,
    ) -> CatalogEntry: ...
    def update(self, kind: CatalogKind, entry_id: int, fields: dict[str, Any]) -> CatalogEntry: ...


class RevisionRepository(Protocol):
    def set_review_state(self, proposal_id: int, expected_revision_id: int, state: str) -> None: ...
    def proposals(self, requirement_id: int) -> list[RequirementProposal]: ...
    def proposal(self, requirement_id: int, proposal_id: int) -> RequirementProposal | None: ...
    def revision(self, requirement_id: int, revision_id: int) -> RequirementRevision | None: ...
    def page(
        self, requirement_id: int, limit: int, before_id: int | None
    ) -> list[RequirementRevision]: ...
    def start(
        self, requirement_id: int, base_revision_id: int | None, actor: User, role: str
    ) -> RequirementProposal: ...
    def append(
        self,
        proposal: RequirementProposal,
        expected_id: int | None,
        actor: User,
        content: dict[str, Any],
        editor_role: str = 'legacy',
        base_active_revision_id: int | None = None,
        review_state: str = 'draft',
    ) -> RequirementRevision: ...


class EscalationRepository(Protocol):
    def active(self, requirement_id: int) -> Escalation | None: ...
    def get(self, requirement_id: int, escalation_id: int) -> Escalation | None: ...
    def page(self, requirement_id: int, limit: int, before_id: int | None) -> list[Escalation]: ...
    def open(
        self,
        requirement_id: int,
        base_active_revision_id: int | None,
        target_revision_id: int | None,
        actor: User,
        reason: str,
    ) -> Escalation: ...
    def close(
        self,
        requirement_id: int,
        escalation_id: int,
        actor: User,
        resolution: str,
        reason: str,
        published_revision_id: int | None = None,
    ) -> Escalation: ...


class ApprovalRepository(Protocol):
    def active_round(self, requirement_id: int) -> ApprovalRound | None: ...
    def locate_round(self, round_id: int) -> int | None: ...
    def add_review(
        self, proposal_id: int, revision_id: int, actor: User, action: ReviewAction, comment: str
    ) -> ProposalReview: ...
    def reviews(self, proposal_id: int) -> list[ProposalReview]: ...
    def configuration(self, proposal_id: int) -> ApprovalConfiguration: ...
    def save_configuration(
        self,
        proposal_id: int,
        expected_version: int,
        mode: ApprovalMode | None,
        approver_ids: frozenset[int],
    ) -> ApprovalConfiguration: ...
    def rounds(
        self, requirement_id: int, limit: int, before_id: int | None
    ) -> list[ApprovalRound]: ...
    def get_round(self, requirement_id: int, round_id: int) -> ApprovalRound | None: ...
    def start_round(
        self,
        requirement_id: int,
        proposal_id: int,
        revision_id: int,
        mode: ApprovalMode,
        approvers: Sequence[User],
        actor: User,
    ) -> ApprovalRound: ...
    def advance_round(self, round_id: int, expected_version: int, state: str) -> None: ...
    def decisions(self, round_id: int) -> list[ApprovalDecision]: ...
    def add_decision(
        self, round_id: int, actor: User, action: ApprovalAction, comment: str
    ) -> ApprovalDecision: ...
