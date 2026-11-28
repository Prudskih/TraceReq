from typing import Annotated

from fastapi import APIRouter, Query

from tracereq.application.commands import (
    CloseEscalation,
    ConfirmChange,
    EscalateChange,
    EscalateRequirement,
)
from tracereq.domain.approvals import ProposalReview
from tracereq.domain.escalations import Escalation, EscalationStatus
from tracereq.web.dependencies import Changes, Escalations

router = APIRouter(prefix='/projects/{project_id}/requirements/{requirement_id}', tags=['Changes'])


@router.post('/proposals/{proposal_id}/confirm-change', status_code=201)
def confirm(
    project_id: int, requirement_id: int, proposal_id: int, command: ConfirmChange, service: Changes
) -> ProposalReview:
    return service.confirm(project_id, requirement_id, proposal_id, command)


@router.post('/proposals/{proposal_id}/escalate-change', status_code=201)
def escalate_change(
    project_id: int,
    requirement_id: int,
    proposal_id: int,
    command: EscalateChange,
    service: Changes,
) -> Escalation:
    return service.escalate(project_id, requirement_id, proposal_id, command)


@router.get('/escalations')
def escalations(
    project_id: int,
    requirement_id: int,
    service: Escalations,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before_id: Annotated[int | None, Query(gt=0)] = None,
) -> list[Escalation]:
    return service.list(project_id, requirement_id, limit, before_id)


@router.get('/escalations/status')
def escalation_status(
    project_id: int, requirement_id: int, service: Escalations
) -> EscalationStatus:
    return service.status(project_id, requirement_id)


@router.post('/escalations', status_code=201)
def open_escalation(
    project_id: int, requirement_id: int, command: EscalateRequirement, service: Escalations
) -> Escalation:
    return service.open(project_id, requirement_id, command)


@router.post('/escalations/{escalation_id}/close')
def close_escalation(
    project_id: int,
    requirement_id: int,
    escalation_id: int,
    command: CloseEscalation,
    service: Escalations,
) -> Escalation:
    return service.close(project_id, requirement_id, escalation_id, command)
