from typing import Annotated

from fastapi import APIRouter, Query

from tracereq.application.commands import PublishComment
from tracereq.domain.comments import CommentPage, RequirementComment
from tracereq.web.dependencies import Comments
from tracereq.web.schemas import CommentOutput, CommentPageOutput

router = APIRouter(
    prefix='/projects/{project_id}/requirements/{requirement_id}/comments', tags=['Comments']
)


@router.get('', response_model=CommentPageOutput)
def list_comments(
    project_id: int,
    requirement_id: int,
    service: Comments,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before_id: Annotated[int | None, Query(gt=0)] = None,
) -> CommentPage:
    return service.page(project_id, requirement_id, limit, before_id)


@router.post('', response_model=CommentOutput, status_code=201)
def publish_comment(
    project_id: int, requirement_id: int, command: PublishComment, service: Comments
) -> RequirementComment:
    return service.publish(project_id, requirement_id, command)
