"""Режимы и неизменяемые решения согласования конкретной редакции."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ApprovalMode(StrEnum):
    ALL = 'all'
    ONE = 'one'


class ApprovalAction(StrEnum):
    APPROVE = 'approve'
    RETURN = 'return'
    REJECT = 'reject'


class ReviewAction(StrEnum):
    ACCEPT = 'accept'
    RETURN = 'return'
    REJECT = 'reject'


@dataclass(frozen=True, slots=True)
class ProposalReview:
    id: int
    proposal_id: int
    revision_id: int
    reviewer_user_id: int
    reviewer_name: str
    action: ReviewAction
    comment: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ApprovalParticipant:
    user_id: int
    username: str


@dataclass(frozen=True, slots=True)
class ApprovalConfiguration:
    proposal_id: int
    mode: ApprovalMode | None
    approver_ids: frozenset[int]
    version: int


@dataclass(frozen=True, slots=True)
class ApprovalRound:
    id: int
    requirement_id: int
    proposal_id: int
    revision_id: int
    mode: ApprovalMode
    approvers: tuple[ApprovalParticipant, ...]
    state: str
    version: int
    started_by_user_id: int
    started_by_name: str
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class ApprovalDecision:
    id: int
    round_id: int
    user_id: int
    username: str
    action: ApprovalAction
    comment: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ApprovalRoundDetails:
    round: ApprovalRound
    decisions: tuple[ApprovalDecision, ...]


@dataclass(frozen=True, slots=True)
class ApprovalBatchItem:
    requirement_id: int
    title: str
    round: ApprovalRound | None
    revision_number: int | None
    problem: str | None = None


@dataclass(frozen=True, slots=True)
class ApprovalBatchPreview:
    items: tuple[ApprovalBatchItem, ...]
    compatible: bool
    mode: ApprovalMode | None
    approvers: tuple[ApprovalParticipant, ...]


def has_required_approvals(
    mode: ApprovalMode,
    approver_ids: frozenset[int],
    approved_ids: frozenset[int],
) -> bool:
    """Положительные решения посторонних не выполняют условие согласования."""
    if not approver_ids:
        return False
    if mode == ApprovalMode.ALL:
        return approver_ids <= approved_ids
    return bool(approver_ids & approved_ids)


def have_same_approval_settings(rounds: Sequence[ApprovalRound]) -> bool:
    """Пакет сопоставляет личности согласующих, а не их изменяемые имена."""
    if not rounds:
        return False
    first = rounds[0]
    approver_ids = frozenset(item.user_id for item in first.approvers)
    return all(
        item.mode == first.mode
        and frozenset(user.user_id for user in item.approvers) == approver_ids
        for item in rounds
    )


def round_outcome(
    mode: ApprovalMode, approver_ids: frozenset[int], decisions: Sequence[ApprovalDecision]
) -> str:
    actions = {item.user_id: item.action for item in decisions if item.user_id in approver_ids}
    approved = frozenset(
        user_id for user_id, action in actions.items() if action == ApprovalAction.APPROVE
    )
    if has_required_approvals(mode, approver_ids, approved):
        return 'approved'
    negatives = set(actions.values()) - {ApprovalAction.APPROVE}
    if negatives and (mode == ApprovalMode.ALL or approver_ids <= actions.keys()):
        return 'rejected' if ApprovalAction.REJECT in negatives else 'returned'
    return 'open'
