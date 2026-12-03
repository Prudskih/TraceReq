from typing import Annotated

from fastapi import APIRouter, Query, Response

from tracereq.application.commands import (
    CreateRequirement,
    DeleteRequirement,
    StartRequirementProposal,
    UpdateRequirement,
)
from tracereq.domain.entities import HistoryEntry, Requirement
from tracereq.domain.revisions import RequirementProposal, RequirementRevision
from tracereq.web.dependencies import Requirements
from tracereq.web.schemas import (
    ArchivedRequirementOutput,
    HistoryOutput,
    MessageOutput,
    RequirementArchiveOutput,
    RequirementDetailsOutput,
    RequirementOutput,
)

router = APIRouter(prefix='/projects/{project_id}/requirements', tags=['Requirements'])


@router.get('/{requirement_id}/editing-roles')
def editing_roles(project_id: int, requirement_id: int, service: Requirements) -> list[str]:
    return service.editing_roles(project_id, requirement_id)


@router.get('', response_model=list[RequirementDetailsOutput])
def list_requirements(
    project_id: int,
    service: Requirements,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    requirement_type_id: Annotated[int | None, Query(gt=0)] = None,
    status_id: Annotated[int | None, Query(gt=0)] = None,
    priority_id: Annotated[int | None, Query(gt=0)] = None,
    search: str = '',
    pending_decision: bool = False,
) -> list[RequirementDetailsOutput]:
    filters = {
        key: value
        for key, value in {
            'requirement_type_id': requirement_type_id,
            'status_id': status_id,
            'priority_id': priority_id,
        }.items()
        if value is not None
    }
    items, total = service.page(project_id, limit, offset, filters, search, pending_decision)
    pending = service.pending_ids(project_id, [item.requirement.id for item in items])
    response.headers['X-Total-Count'] = str(total)
    return [
        RequirementDetailsOutput.from_details(item).model_copy(
            update={'requires_my_decision': item.requirement.id in pending}
        )
        for item in items
    ]


@router.get('/summary')
def requirement_summary(
    project_id: int,
    service: Requirements,
    status_id: Annotated[int | None, Query(gt=0)] = None,
    priority_id: Annotated[int | None, Query(gt=0)] = None,
    search: str = '',
    pending_decision: bool = False,
) -> dict:
    filters = {
        key: value
        for key, value in {'status_id': status_id, 'priority_id': priority_id}.items()
        if value is not None
    }
    return service.summary(project_id, filters, search, pending_decision)


@router.get('/archive', response_model=list[ArchivedRequirementOutput])
def list_archived_requirements(
    project_id: int,
    service: Requirements,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ArchivedRequirementOutput]:
    items, total = service.archive_page(project_id, limit, offset)
    response.headers['X-Total-Count'] = str(total)
    return [
        ArchivedRequirementOutput.model_validate(item).model_copy(
            update={'can_restore': service.can_restore(item)}
        )
        for item in items
    ]


@router.post('', response_model=RequirementOutput, status_code=201)
def create_requirement(
    project_id: int,
    command: CreateRequirement,
    service: Requirements,
) -> Requirement:
    return service.create(project_id, command)


@router.get('/{requirement_id}', response_model=RequirementDetailsOutput)
def get_requirement(
    project_id: int,
    requirement_id: int,
    service: Requirements,
) -> RequirementDetailsOutput:
    return RequirementDetailsOutput.from_details(
        service.details(project_id, requirement_id)
    ).model_copy(
        update={
            'requires_my_decision': requirement_id
            in service.pending_ids(project_id, [requirement_id])
        }
    )


@router.put('/{requirement_id}', response_model=RequirementOutput)
def update_requirement(
    project_id: int,
    requirement_id: int,
    command: UpdateRequirement,
    service: Requirements,
) -> Requirement:
    return service.update(project_id, requirement_id, command)


@router.delete('/{requirement_id}', response_model=MessageOutput)
def delete_requirement(
    project_id: int,
    requirement_id: int,
    service: Requirements,
    command: DeleteRequirement | None = None,
) -> MessageOutput:
    service.delete(project_id, requirement_id)
    return MessageOutput(message='Requirement deleted successfully')


@router.post('/{requirement_id}/archive', response_model=RequirementArchiveOutput)
def archive_requirement(project_id: int, requirement_id: int, service: Requirements) -> Requirement:
    return service.archive(project_id, requirement_id)


@router.post('/{requirement_id}/restore', response_model=RequirementArchiveOutput)
def restore_requirement(project_id: int, requirement_id: int, service: Requirements) -> Requirement:
    return service.restore(project_id, requirement_id)


@router.get('/{requirement_id}/history', response_model=list[HistoryOutput])
def requirement_history(
    project_id: int,
    requirement_id: int,
    service: Requirements,
) -> list[HistoryEntry]:
    return service.history(project_id, requirement_id)


@router.get('/{requirement_id}/proposals')
def proposals(
    project_id: int, requirement_id: int, service: Requirements
) -> list[RequirementProposal]:
    return service.proposals(project_id, requirement_id)


@router.post('/{requirement_id}/proposals', status_code=201)
def start_proposal(
    project_id: int, requirement_id: int, command: StartRequirementProposal, service: Requirements
) -> RequirementProposal:
    return service.start_proposal(project_id, requirement_id, command)


@router.put('/{requirement_id}/proposals/{proposal_id}')
def save_proposal(
    project_id: int,
    requirement_id: int,
    proposal_id: int,
    command: UpdateRequirement,
    service: Requirements,
) -> RequirementRevision:
    return service.save_proposal(project_id, requirement_id, proposal_id, command)


@router.get('/{requirement_id}/revisions')
def revisions(
    project_id: int,
    requirement_id: int,
    service: Requirements,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before_id: Annotated[int | None, Query(gt=0)] = None,
) -> list[RequirementRevision]:
    return service.revisions(project_id, requirement_id, limit, before_id)


@router.get('/{requirement_id}/revisions/{revision_id}')
def revision(
    project_id: int, requirement_id: int, revision_id: int, service: Requirements
) -> RequirementRevision:
    return service.revision(project_id, requirement_id, revision_id)
