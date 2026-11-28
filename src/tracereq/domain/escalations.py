"""Эскалация сохраняет основание, участников и исход завершения."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Escalation:
    id: int
    requirement_id: int
    base_active_revision_id: int | None
    target_revision_id: int | None
    initiator_user_id: int
    initiator_name: str
    reason: str
    state: str
    created_at: datetime
    closed_at: datetime | None
    closed_by_user_id: int | None
    closed_by_name: str | None
    resolution: str | None
    resolution_reason: str | None
    published_revision_id: int | None


@dataclass(frozen=True, slots=True)
class EscalationStatus:
    active: Escalation | None
    can_close: bool
    can_open: bool
