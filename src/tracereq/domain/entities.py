"""Независимые от ORM снимки сущностей и результаты операций."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

ARCHIVE_RETENTION = timedelta(days=7)


@dataclass(frozen=True, slots=True)
class Project:
    id: int
    name: str
    description: str
    created_at: datetime | None


@dataclass(frozen=True, slots=True)
class Requirement:
    id: int
    project_id: int
    title: str
    description: str
    requirement_type: str
    status: str
    priority: str
    source: str
    author: str
    created_at: datetime | None
    updated_at: datetime | None
    author_user_id: int | None = None
    requirement_type_id: int | None = None
    priority_id: int | None = None
    status_id: int | None = None
    sources: tuple['RequirementSource', ...] = ()
    creator_role: str = 'legacy'
    primary_proposal_id: int | None = None
    active_revision_id: int | None = None
    has_open_escalation: bool = False
    archived_at: datetime | None = None
    archived_by_user_id: int | None = None

    @property
    def archive_delete_at(self) -> datetime | None:
        return self.archived_at + ARCHIVE_RETENTION if self.archived_at is not None else None

    def snapshot(self) -> dict[str, Any]:
        """Совместимый с существующим JSON-журналом снимок требования."""
        return {
            'id': self.id,
            'project_id': self.project_id,
            'title': self.title,
            'description': self.description,
            'requirement_type': self.requirement_type,
            'status': self.status,
            'priority': self.priority,
            'requirement_type_id': self.requirement_type_id,
            'priority_id': self.priority_id,
            'status_id': self.status_id,
            'sources': [
                {'user_id': item.user_id, 'username': item.username} for item in self.sources
            ],
            'source': self.source,
            'author': self.author,
            'author_user_id': self.author_user_id,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


@dataclass(frozen=True, slots=True)
class Link:
    id: int
    source_requirement_id: int
    target_requirement_id: int
    link_type: str
    link_type_id: int | None = None
    is_symmetric: bool = False


@dataclass(frozen=True, slots=True)
class RequirementSource:
    user_id: int
    username: str


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    id: int
    requirement_id: int
    changed_by: str | None
    changed_at: datetime | None
    change_type: str | None
    old_values: dict[str, Any] | None
    new_values: dict[str, Any] | None
    changed_by_user_id: int | None = None


@dataclass(frozen=True, slots=True)
class RequirementDetails:
    requirement: Requirement
    outgoing_links: list[Link]
    incoming_links: list[Link]


@dataclass(frozen=True, slots=True)
class TraceabilityReport:
    requirements: list[Requirement]
    links: list[Link]

    def matrix(self) -> dict[int, dict[int, str]]:
        result: dict[int, dict[int, str]] = {}
        for link in self.links:
            result.setdefault(link.source_requirement_id, {})[link.target_requirement_id] = str(
                link.link_type
            )
            if link.is_symmetric:
                result.setdefault(link.target_requirement_id, {})[link.source_requirement_id] = str(
                    link.link_type
                )
        return result
