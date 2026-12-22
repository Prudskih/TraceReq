"""ORM-отображение таблиц; схема обслуживается отдельными миграциями Alembic."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    column,
    false,
    select,
    table,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, column_property, mapped_column

from tracereq.domain.access import ProjectRole
from tracereq.domain.approvals import ApprovalAction, ApprovalMode, ReviewAction
from tracereq.domain.catalogs import CatalogKind
from tracereq.domain.enums import LinkType, Priority, RequirementStatus, RequirementType


def utc_now() -> datetime:
    # Existing columns store naive UTC timestamps.
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


escalation_lookup = table(
    'requirement_escalations', column('requirement_id', Integer), column('state', String)
)


class UserRow(Base):
    __tablename__ = 'users'
    __table_args__ = (UniqueConstraint('issuer', 'subject', name='uq_users_external_identity'),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    issuer: Mapped[str] = mapped_column(String(2048), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    username: Mapped[str] = mapped_column(String(200), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(300), nullable=True)


class LoginSessionRow(Base):
    __tablename__ = 'login_sessions'

    token_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    identity_expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    idle_expires_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    is_system_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )


class ProjectCreationGrantRow(Base):
    __tablename__ = 'project_creation_grants'
    user_id: Mapped[int] = mapped_column(
        ForeignKey('users.id', ondelete='CASCADE'), primary_key=True
    )


class MembershipRow(Base):
    __tablename__ = 'project_memberships'
    project_id: Mapped[int] = mapped_column(
        ForeignKey('projects.id', ondelete='CASCADE'), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True, index=True)


class MembershipRoleRow(Base):
    __tablename__ = 'project_membership_roles'
    __table_args__ = (
        ForeignKeyConstraint(
            ['project_id', 'user_id'],
            ['project_memberships.project_id', 'project_memberships.user_id'],
            name='fk_membership_roles_membership',
            ondelete='CASCADE',
        ),
    )
    project_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[ProjectRole] = mapped_column(
        Enum(
            ProjectRole,
            native_enum=False,
            create_constraint=True,
            name='project_role',
            values_callable=lambda enum: [role.value for role in enum],
        ),
        primary_key=True,
    )


class ProjectRow(Base):
    __tablename__ = 'projects'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(1000), nullable=False, default='')
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utc_now)


class CatalogEntryRow(Base):
    __tablename__ = 'requirement_catalog_entries'
    __table_args__ = (
        UniqueConstraint('project_id', 'kind', 'code', name='uq_catalog_code'),
        UniqueConstraint('project_id', 'kind', 'name', name='uq_catalog_name'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey('projects.id', ondelete='CASCADE'), nullable=False, index=True
    )
    kind: Mapped[CatalogKind] = mapped_column(
        Enum(
            CatalogKind,
            native_enum=False,
            create_constraint=True,
            name='catalog_kind',
            values_callable=lambda enum: [kind.value for kind in enum],
        ),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    short_label: Mapped[str | None] = mapped_column(String(12))
    color: Mapped[str | None] = mapped_column(String(7))


class RequirementRow(Base):
    __tablename__ = 'requirements'
    __table_args__ = (Index('ix_requirements_archived_at_id', 'archived_at', 'id'),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workflow_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default='0', default=0
    )
    has_open_escalation = column_property(
        select(1)
        .select_from(escalation_lookup)
        .where(escalation_lookup.c.requirement_id == id, escalation_lookup.c.state == 'open')
        .correlate_except(escalation_lookup)
        .exists()
    )
    project_id: Mapped[int] = mapped_column(ForeignKey('projects.id'), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime)
    archived_by_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    description: Mapped[str | None] = mapped_column(Text)
    # Compatibility columns retain the old SQL enum types. Catalog IDs below are
    # authoritative; custom entries use a fallback only in these legacy columns.
    requirement_type: Mapped[RequirementType] = mapped_column(Enum(RequirementType), nullable=False)
    status: Mapped[RequirementStatus | None] = mapped_column(
        Enum(RequirementStatus),
        default=RequirementStatus.DRAFT,
    )
    priority: Mapped[Priority | None] = mapped_column(Enum(Priority), default=Priority.MEDIUM)
    source: Mapped[str | None] = mapped_column(String(500))
    author: Mapped[str | None] = mapped_column(String(200))
    author_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utc_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=utc_now, onupdate=utc_now)
    requirement_type_id: Mapped[int | None] = mapped_column(
        ForeignKey('requirement_catalog_entries.id')
    )
    priority_id: Mapped[int | None] = mapped_column(ForeignKey('requirement_catalog_entries.id'))
    status_id: Mapped[int | None] = mapped_column(ForeignKey('requirement_catalog_entries.id'))
    type_label = column_property(
        select(CatalogEntryRow.name)
        .where(CatalogEntryRow.id == requirement_type_id)
        .scalar_subquery()
    )
    priority_label = column_property(
        select(CatalogEntryRow.name).where(CatalogEntryRow.id == priority_id).scalar_subquery()
    )
    status_label = column_property(
        select(CatalogEntryRow.name).where(CatalogEntryRow.id == status_id).scalar_subquery()
    )
    source_participants: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list, server_default='[]'
    )
    creator_role: Mapped[str] = mapped_column(
        String(32), nullable=False, default='legacy', server_default='legacy'
    )
    primary_proposal_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            'requirement_proposals.id',
            use_alter=True,
            name='fk_requirement_primary_proposal',
        )
    )
    active_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            'requirement_revisions.id',
            use_alter=True,
            name='fk_requirement_active_revision',
        )
    )


class RequirementProposalRow(Base):
    __tablename__ = 'requirement_proposals'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requirement_id: Mapped[int] = mapped_column(
        ForeignKey('requirements.id', ondelete='CASCADE'), index=True
    )
    base_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            'requirement_revisions.id',
            use_alter=True,
            name='fk_proposal_base_revision',
            ondelete='SET NULL',
        )
    )
    head_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            'requirement_revisions.id',
            use_alter=True,
            name='fk_proposal_head_revision',
            ondelete='SET NULL',
        )
    )
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    creator_name: Mapped[str] = mapped_column(String(200))
    creator_role: Mapped[str] = mapped_column(String(32))
    review_state: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utc_now)


class RequirementRevisionRow(Base):
    __tablename__ = 'requirement_revisions'
    __table_args__ = (
        UniqueConstraint('proposal_id', 'number', name='uq_proposal_revision_number'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requirement_id: Mapped[int] = mapped_column(
        ForeignKey('requirements.id', ondelete='CASCADE'), index=True
    )
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey('requirement_proposals.id', ondelete='CASCADE')
    )
    number: Mapped[int] = mapped_column(Integer)
    editor_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    editor_name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utc_now)
    content: Mapped[dict[str, Any]] = mapped_column(JSON)
    editor_role: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default='legacy', default='legacy'
    )
    base_active_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey('requirement_revisions.id', use_alter=True, name='fk_revision_base_active')
    )


class EscalationRow(Base):
    __tablename__ = 'requirement_escalations'
    __table_args__ = (
        Index(
            'uq_open_escalation_requirement',
            'requirement_id',
            unique=True,
            sqlite_where=text("state = 'open'"),
            postgresql_where=text("state = 'open'"),
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requirement_id: Mapped[int] = mapped_column(
        ForeignKey('requirements.id', ondelete='CASCADE'), index=True
    )
    base_active_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey('requirement_revisions.id', ondelete='CASCADE')
    )
    target_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey('requirement_revisions.id', ondelete='CASCADE')
    )
    initiator_user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    initiator_name: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime)
    closed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    closed_by_name: Mapped[str | None] = mapped_column(String(200))
    resolution: Mapped[str | None] = mapped_column(String(32))
    resolution_reason: Mapped[str | None] = mapped_column(Text)
    published_revision_id: Mapped[int | None] = mapped_column(
        ForeignKey('requirement_revisions.id', ondelete='CASCADE')
    )


class LinkRow(Base):
    __tablename__ = 'links'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_requirement_id: Mapped[int] = mapped_column(
        ForeignKey('requirements.id'), nullable=False, index=True
    )
    target_requirement_id: Mapped[int] = mapped_column(
        ForeignKey('requirements.id'), nullable=False, index=True
    )
    link_type: Mapped[LinkType] = mapped_column(Enum(LinkType), nullable=False)
    link_type_id: Mapped[int | None] = mapped_column(ForeignKey('link_type_entries.id'))
    type_label = column_property(
        select(column('name'))
        .select_from(table('link_type_entries', column('id'), column('name')))
        .where(column('id') == link_type_id)
        .scalar_subquery()
    )
    symmetric_flag = column_property(
        select(column('is_symmetric'))
        .select_from(table('link_type_entries', column('id'), column('is_symmetric')))
        .where(column('id') == link_type_id)
        .scalar_subquery()
    )


class LinkTypeEntryRow(Base):
    __tablename__ = 'link_type_entries'
    __table_args__ = (
        UniqueConstraint('project_id', 'code', name='uq_link_type_code'),
        UniqueConstraint('project_id', 'name', name='uq_link_type_name'),
        Index('uq_link_type_short_label', 'project_id', 'short_label', unique=True),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey('projects.id', ondelete='CASCADE'), index=True
    )
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_symmetric: Mapped[bool] = mapped_column(Boolean, default=False)
    short_label: Mapped[str | None] = mapped_column(String(3))


class LinkSlotRow(Base):
    __tablename__ = 'link_slots'
    source_id: Mapped[int] = mapped_column(ForeignKey('requirements.id'), primary_key=True)
    target_id: Mapped[int] = mapped_column(ForeignKey('requirements.id'), primary_key=True)
    link_id: Mapped[int] = mapped_column(ForeignKey('links.id', ondelete='CASCADE'), index=True)


class HistoryRow(Base):
    __tablename__ = 'requirement_history'

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requirement_id: Mapped[int] = mapped_column(
        ForeignKey('requirements.id'), nullable=False, index=True
    )
    changed_by: Mapped[str | None] = mapped_column(String(200))
    changed_by_user_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    changed_at: Mapped[datetime | None] = mapped_column(DateTime, default=utc_now)
    change_type: Mapped[str | None] = mapped_column(String(50))
    old_values: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    new_values: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class RequirementCommentRow(Base):
    __tablename__ = 'requirement_comments'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requirement_id: Mapped[int] = mapped_column(
        ForeignKey('requirements.id', ondelete='CASCADE'), nullable=False, index=True
    )
    author_user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False)
    author_name: Mapped[str] = mapped_column(String(200), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)


class ApprovalConfigurationRow(Base):
    __tablename__ = 'approval_configurations'
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey('requirement_proposals.id', ondelete='CASCADE'), primary_key=True
    )
    mode: Mapped[ApprovalMode | None] = mapped_column(
        Enum(
            ApprovalMode,
            native_enum=False,
            create_constraint=True,
            name='approval_config_mode',
            values_callable=lambda enum: [item.value for item in enum],
        )
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)


class ApprovalConfigurationMemberRow(Base):
    __tablename__ = 'approval_configuration_members'
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey('approval_configurations.proposal_id', ondelete='CASCADE'), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)


class ApprovalRoundRow(Base):
    __tablename__ = 'approval_rounds'
    __table_args__ = (
        Index(
            'uq_open_round_requirement',
            'requirement_id',
            unique=True,
            sqlite_where=text("state = 'open'"),
            postgresql_where=text("state = 'open'"),
        ),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requirement_id: Mapped[int] = mapped_column(
        ForeignKey('requirements.id', ondelete='CASCADE'), index=True
    )
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey('requirement_proposals.id', ondelete='CASCADE'), index=True
    )
    revision_id: Mapped[int] = mapped_column(
        ForeignKey('requirement_revisions.id', ondelete='CASCADE')
    )
    mode: Mapped[ApprovalMode] = mapped_column(
        Enum(
            ApprovalMode,
            native_enum=False,
            create_constraint=True,
            name='approval_round_mode',
            values_callable=lambda enum: [item.value for item in enum],
        )
    )
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    started_by_user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    started_by_name: Mapped[str] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class ApprovalRoundMemberRow(Base):
    __tablename__ = 'approval_round_members'
    round_id: Mapped[int] = mapped_column(
        ForeignKey('approval_rounds.id', ondelete='CASCADE'), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), primary_key=True)
    username: Mapped[str] = mapped_column(String(200))


class ApprovalDecisionRow(Base):
    __tablename__ = 'approval_decisions'
    __table_args__ = (UniqueConstraint('round_id', 'user_id', name='uq_decision_round_user'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    round_id: Mapped[int] = mapped_column(
        ForeignKey('approval_rounds.id', ondelete='CASCADE'), index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    username: Mapped[str] = mapped_column(String(200))
    action: Mapped[ApprovalAction] = mapped_column(
        Enum(
            ApprovalAction,
            native_enum=False,
            create_constraint=True,
            name='approval_action',
            values_callable=lambda enum: [item.value for item in enum],
        )
    )
    comment: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)


class JiraGrantRow(Base):
    __tablename__ = 'jira_grants'
    __table_args__ = (UniqueConstraint('client_id', 'account_id', name='uq_jira_grant_identity'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[str] = mapped_column(String(300))
    account_id: Mapped[str] = mapped_column(String(300))
    access: Mapped[str] = mapped_column(Text)
    refresh: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    version: Mapped[int] = mapped_column(Integer, default=0, server_default='0')


class AnalysisSettingsRow(Base):
    __tablename__ = 'analysis_settings'
    project_id: Mapped[int] = mapped_column(
        ForeignKey('projects.id', ondelete='CASCADE'), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    context_limit: Mapped[int | None] = mapped_column(Integer)
    context_max_bytes: Mapped[int | None] = mapped_column(Integer)
    glossary: Mapped[list[list[str]] | None] = mapped_column(JSON)


class JiraConnectionRow(Base):
    __tablename__ = 'jira_connections'
    project_id: Mapped[int] = mapped_column(
        ForeignKey('projects.id', ondelete='CASCADE'), primary_key=True
    )
    grant_id: Mapped[int] = mapped_column(ForeignKey('jira_grants.id'))
    cloud_id: Mapped[str] = mapped_column(String(100))
    site_url: Mapped[str] = mapped_column(String(300))
    remote_project_id: Mapped[str] = mapped_column(String(100))
    remote_project_key: Mapped[str] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer, default=0, server_default='0')


class JiraOAuthStateRow(Base):
    __tablename__ = 'jira_oauth_states'
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey('projects.id', ondelete='CASCADE'))
    session_digest: Mapped[str] = mapped_column(
        ForeignKey('login_sessions.token_digest', ondelete='CASCADE')
    )
    site_url: Mapped[str] = mapped_column(String(300))
    project_key: Mapped[str] = mapped_column(String(100))
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class GitRepositoryRow(Base):
    __tablename__ = 'git_repositories'
    __table_args__ = {'sqlite_autoincrement': True}
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey('projects.id', ondelete='CASCADE'), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    url: Mapped[str] = mapped_column(String(500))
    username: Mapped[str] = mapped_column(String(200))
    encrypted_token: Mapped[str | None] = mapped_column(Text)


class JiraBindingRow(Base):
    __tablename__ = 'jira_bindings'
    requirement_id: Mapped[int] = mapped_column(
        ForeignKey('requirements.id', ondelete='CASCADE'), primary_key=True
    )
    issue_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    issue_key: Mapped[str] = mapped_column(String(100))


class ProposalReviewRow(Base):
    __tablename__ = 'proposal_reviews'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey('requirement_proposals.id', ondelete='CASCADE'), index=True
    )
    revision_id: Mapped[int] = mapped_column(
        ForeignKey('requirement_revisions.id', ondelete='CASCADE')
    )
    reviewer_user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    reviewer_name: Mapped[str] = mapped_column(String(200))
    action: Mapped[ReviewAction] = mapped_column(
        Enum(
            ReviewAction,
            native_enum=False,
            create_constraint=True,
            name='review_action',
            values_callable=lambda enum: [item.value for item in enum],
        )
    )
    comment: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now)
