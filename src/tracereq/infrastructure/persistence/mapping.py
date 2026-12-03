"""ORM-объекты не выходят за границу слоя хранения."""

from tracereq.domain.entities import HistoryEntry, Link, Project, Requirement, RequirementSource
from tracereq.domain.enums import Priority, RequirementStatus
from tracereq.infrastructure.persistence.models import (
    HistoryRow,
    LinkRow,
    ProjectRow,
    RequirementRow,
)


def project_entity(row: ProjectRow) -> Project:
    return Project(row.id, row.name, row.description, row.created_at)


def requirement_entity(row: RequirementRow) -> Requirement:
    return Requirement(
        id=row.id,
        project_id=row.project_id,
        title=row.title,
        description=row.description or '',
        requirement_type=row.type_label or row.requirement_type.value,
        status=row.status_label or (row.status or RequirementStatus.DRAFT).value,
        priority=row.priority_label or (row.priority or Priority.MEDIUM).value,
        source=', '.join(item['username'] for item in row.source_participants)
        if row.source_participants
        else row.source or '',
        author=row.author or '',
        created_at=row.created_at,
        updated_at=row.updated_at,
        author_user_id=row.author_user_id,
        requirement_type_id=row.requirement_type_id,
        priority_id=row.priority_id,
        status_id=row.status_id,
        sources=tuple(
            RequirementSource(item['user_id'], item['username']) for item in row.source_participants
        ),
        creator_role=row.creator_role,
        primary_proposal_id=row.primary_proposal_id,
        active_revision_id=row.active_revision_id,
        has_open_escalation=row.has_open_escalation,
        archived_at=row.archived_at,
        archived_by_user_id=row.archived_by_user_id,
    )


def link_entity(row: LinkRow) -> Link:
    return Link(
        row.id,
        row.source_requirement_id,
        row.target_requirement_id,
        row.type_label or row.link_type.value,
        row.link_type_id,
        bool(row.symmetric_flag),
    )


def history_entity(row: HistoryRow) -> HistoryEntry:
    return HistoryEntry(
        row.id,
        row.requirement_id,
        row.changed_by,
        row.changed_at,
        row.change_type,
        row.old_values,
        row.new_values,
        row.changed_by_user_id,
    )
