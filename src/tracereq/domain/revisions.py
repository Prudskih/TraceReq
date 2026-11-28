"""Неизменяемые снимки и независимые предлагаемые ветки."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class RequirementProposal:
    id: int
    requirement_id: int
    base_revision_id: int | None
    head_revision_id: int | None
    created_by_user_id: int | None
    creator_name: str
    creator_role: str
    review_state: str
    created_at: datetime | None


@dataclass(frozen=True, slots=True)
class RequirementRevision:
    id: int
    requirement_id: int
    proposal_id: int
    number: int
    editor_user_id: int | None
    editor_name: str
    created_at: datetime | None
    content: dict[str, Any]
    editor_role: str = 'legacy'
    base_active_revision_id: int | None = None
