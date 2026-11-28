from typing import Annotated

from fastapi import APIRouter, Query

from tracereq.application.commands import (
    ConfigureApproval,
    OpenApprovalRound,
    PreviewBatchApproval,
    RecordApprovalDecision,
    RecordBatchApprovalDecision,
    ReviewProposal,
)
from tracereq.domain.approvals import (
    ApprovalBatchPreview,
    ApprovalConfiguration,
    ApprovalRound,
    ApprovalRoundDetails,
    ProposalReview,
)
from tracereq.domain.identity import User
from tracereq.web.dependencies import Approvals
from tracereq.web.schemas import UserOutput

router = APIRouter(
    prefix='/projects/{project_id}/requirements/{requirement_id}', tags=['Approvals']
)
batch_router = APIRouter(prefix='/projects/{project_id}/approval-decisions', tags=['Approvals'])


@router.get('/proposals/{proposal_id}/approval-settings')
def configuration(
    project_id: int, requirement_id: int, proposal_id: int, service: Approvals
) -> ApprovalConfiguration:
    return service.configuration(project_id, requirement_id, proposal_id)


@router.get('/approval-rounds')
def rounds(
    project_id: int,
    requirement_id: int,
    service: Approvals,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before_id: Annotated[int | None, Query(gt=0)] = None,
) -> list[ApprovalRound]:
    return service.rounds(project_id, requirement_id, limit, before_id)


@router.get('/approval-rounds/{round_id}')
def details(
    project_id: int, requirement_id: int, round_id: int, service: Approvals
) -> ApprovalRoundDetails:
    return service.details(project_id, requirement_id, round_id)


@router.get('/proposals/{proposal_id}/approval-candidates', response_model=list[UserOutput])
def candidates(
    project_id: int, requirement_id: int, proposal_id: int, service: Approvals
) -> list[User]:
    return service.candidates(project_id, requirement_id, proposal_id)


@router.put('/proposals/{proposal_id}/approval-settings')
def configure(
    project_id: int,
    requirement_id: int,
    proposal_id: int,
    command: ConfigureApproval,
    service: Approvals,
) -> ApprovalConfiguration:
    return service.configure(project_id, requirement_id, proposal_id, command)


@router.post('/proposals/{proposal_id}/reviews', status_code=201)
def review(
    project_id: int,
    requirement_id: int,
    proposal_id: int,
    command: ReviewProposal,
    service: Approvals,
) -> ProposalReview:
    return service.review(project_id, requirement_id, proposal_id, command)


@router.get('/proposals/{proposal_id}/reviews')
def reviews(
    project_id: int, requirement_id: int, proposal_id: int, service: Approvals
) -> list[ProposalReview]:
    return service.review_history(project_id, requirement_id, proposal_id)


@router.post('/proposals/{proposal_id}/approval-rounds', status_code=201)
def start(
    project_id: int,
    requirement_id: int,
    proposal_id: int,
    command: OpenApprovalRound,
    service: Approvals,
) -> ApprovalRound:
    return service.start(project_id, requirement_id, proposal_id, command)


@router.post('/approval-rounds/{round_id}/decisions', status_code=201)
def decide(
    project_id: int,
    requirement_id: int,
    round_id: int,
    command: RecordApprovalDecision,
    service: Approvals,
) -> ApprovalRoundDetails:
    return service.decide(project_id, requirement_id, round_id, command)


@batch_router.post('/preview')
def preview_batch(
    project_id: int, command: PreviewBatchApproval, service: Approvals
) -> ApprovalBatchPreview:
    return service.preview_batch(project_id, command)


@batch_router.post('', status_code=201)
def decide_batch(
    project_id: int, command: RecordBatchApprovalDecision, service: Approvals
) -> list[ApprovalRoundDetails]:
    return service.decide_batch(project_id, command)
