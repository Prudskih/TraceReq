"""Одна SQLAlchemy-сессия на запрос; commit выполняется только сценарием."""

from contextlib import AbstractContextManager
from types import TracebackType
from typing import Self

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from tracereq.application.analysis_ports import AnalysisSettingsRepository
from tracereq.application.git_ports import GitRepositoryStore
from tracereq.application.jira_ports import JiraRepository
from tracereq.application.ports import (
    ApprovalRepository,
    CatalogRepository,
    CommentRepository,
    EscalationRepository,
    HistoryRepository,
    LinkRepository,
    LoginSessionRepository,
    MembershipRepository,
    ProjectCreationGrantRepository,
    ProjectRepository,
    RequirementRepository,
    RevisionRepository,
    UserRepository,
)
from tracereq.domain.errors import Conflict
from tracereq.domain.matrix import MatrixArea, MatrixSnapshot
from tracereq.infrastructure.persistence.access import (
    SqlAlchemyMembershipRepository,
    SqlAlchemyProjectCreationGrantRepository,
)
from tracereq.infrastructure.persistence.analysis_settings import (
    SqlAlchemyAnalysisSettingsRepository,
)
from tracereq.infrastructure.persistence.approvals import SqlAlchemyApprovalRepository
from tracereq.infrastructure.persistence.catalogs import SqlAlchemyCatalogRepository
from tracereq.infrastructure.persistence.comments import SqlAlchemyCommentRepository
from tracereq.infrastructure.persistence.escalations import SqlAlchemyEscalationRepository
from tracereq.infrastructure.persistence.git import SqlAlchemyGitRepositoryStore
from tracereq.infrastructure.persistence.history import SqlAlchemyHistoryRepository
from tracereq.infrastructure.persistence.identity import (
    SqlAlchemyLoginSessionRepository,
    SqlAlchemyUserRepository,
)
from tracereq.infrastructure.persistence.jira import SqlAlchemyJiraRepository
from tracereq.infrastructure.persistence.links import SqlAlchemyLinkRepository
from tracereq.infrastructure.persistence.matrix import matrix_area, matrix_snapshot
from tracereq.infrastructure.persistence.projects import SqlAlchemyProjectRepository
from tracereq.infrastructure.persistence.read_session import read_snapshot
from tracereq.infrastructure.persistence.requirements import SqlAlchemyRequirementRepository
from tracereq.infrastructure.persistence.revisions import SqlAlchemyRevisionRepository


class SqlAlchemyUnitOfWork:
    analysis_settings: AnalysisSettingsRepository
    git: GitRepositoryStore
    jira: JiraRepository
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

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def read_snapshot(self) -> AbstractContextManager[None]:
        return read_snapshot(self._session)

    def matrix_snapshot(self, project_id: int) -> AbstractContextManager[MatrixSnapshot]:
        return matrix_snapshot(self._session_factory, project_id)

    def matrix_area(
        self,
        project_id: int,
        row_offset: int,
        column_offset: int,
        size: int,
        row_type_id: int | None = None,
        column_type_id: int | None = None,
        group_by_type: bool = False,
    ) -> MatrixArea:
        return matrix_area(
            self._session_factory,
            project_id,
            row_offset,
            column_offset,
            size,
            row_type_id,
            column_type_id,
            group_by_type,
        )

    def __enter__(self) -> Self:
        self._session = self._session_factory()
        self.analysis_settings = SqlAlchemyAnalysisSettingsRepository(self._session)
        self.git = SqlAlchemyGitRepositoryStore(self._session)
        self.jira = SqlAlchemyJiraRepository(self._session)
        self.escalations = SqlAlchemyEscalationRepository(self._session)
        self.approvals = SqlAlchemyApprovalRepository(self._session)
        self.revisions = SqlAlchemyRevisionRepository(self._session)
        self.catalogs = SqlAlchemyCatalogRepository(self._session)
        self.comments = SqlAlchemyCommentRepository(self._session)
        self.memberships = SqlAlchemyMembershipRepository(self._session)
        self.project_creation_grants = SqlAlchemyProjectCreationGrantRepository(self._session)
        self.users = SqlAlchemyUserRepository(self._session)
        self.login_sessions = SqlAlchemyLoginSessionRepository(self._session)
        self.projects = SqlAlchemyProjectRepository(self._session)
        self.requirements = SqlAlchemyRequirementRepository(self._session)
        self.links = SqlAlchemyLinkRepository(self._session)
        self.history = SqlAlchemyHistoryRepository(self._session)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            self.rollback()
        finally:
            self._session.close()
        if isinstance(exc, IntegrityError):
            raise Conflict('Операция нарушает уникальность или связи данных') from exc

    def commit(self) -> None:
        try:
            self._session.commit()
        except IntegrityError as exc:
            self.rollback()
            raise Conflict('Операция нарушает уникальность или связи данных') from exc

    def rollback(self) -> None:
        self._session.rollback()
