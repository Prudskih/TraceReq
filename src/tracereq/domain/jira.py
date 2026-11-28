"""Данные интеграции Jira без HTTP, ORM и секретов в публичных представлениях."""

from dataclasses import dataclass, field
from datetime import datetime

from tracereq.domain.errors import ApplicationError


class JiraUnavailable(ApplicationError):
    def __init__(
        self, message: str = 'Jira недоступна. Проверьте подключение и повторите запрос.'
    ) -> None:
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class JiraTokens:
    access: str = field(repr=False)
    refresh: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class JiraProject:
    cloud_id: str
    site_url: str
    project_id: str
    project_key: str


@dataclass(frozen=True, slots=True)
class JiraIssue:
    id: str
    key: str
    project_id: str
    summary: str
    status: str


@dataclass(frozen=True, slots=True)
class JiraGrant:
    id: int
    access: str = field(repr=False)
    refresh: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class JiraConnection:
    project_id: int
    grant_id: int
    remote: JiraProject


@dataclass(frozen=True, slots=True)
class JiraState:
    digest: str
    project_id: int
    session_digest: str
    site_url: str
    project_key: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class JiraBinding:
    requirement_id: int
    issue_id: str
    issue_key: str


@dataclass(frozen=True, slots=True)
class JiraLinkedIssue:
    id: str
    key: str
    url: str
    summary: str | None
    status: str | None
    available: bool


@dataclass(frozen=True, slots=True)
class JiraIssueList:
    connected: bool
    issues: tuple[JiraLinkedIssue, ...]
