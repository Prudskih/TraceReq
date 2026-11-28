from typing import Annotated

from fastapi import APIRouter, Query
from starlette.responses import FileResponse
from starlette.types import Receive, Scope, Send

from tracereq.application.ports import ExportArtifact
from tracereq.domain.matrix import GraphNode, MatrixArea
from tracereq.web.dependencies import Reports, Requirements
from tracereq.web.schemas import LinkOutput, MatrixOutput, RequirementOutput

router = APIRouter(prefix='/projects/{project_id}', tags=['Traceability'])
XLSX_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


class MatrixFileResponse(FileResponse):
    def __init__(self, artifact: ExportArtifact) -> None:
        self._artifact = artifact
        super().__init__(
            artifact.path, media_type=XLSX_MEDIA_TYPE, filename='requirements_matrix.xlsx'
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._artifact.close()


@router.get('/matrix/area')
def matrix_area(
    project_id: int,
    service: Reports,
    row_offset: Annotated[int, Query(ge=0)] = 0,
    column_offset: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 50,
    row_type_id: Annotated[int | None, Query(gt=0)] = None,
    column_type_id: Annotated[int | None, Query(gt=0)] = None,
    group_by_type: bool = False,
) -> MatrixArea:
    return service.area(
        project_id, row_offset, column_offset, size, row_type_id, column_type_id, group_by_type
    )


@router.get('/graph/search')
def graph_search(project_id: int, service: Reports, search: str = '') -> list[GraphNode]:
    return service.graph_search(project_id, search)


@router.get('/graph/requirements/{requirement_id}', response_model=RequirementOutput)
def graph_description(
    project_id: int, requirement_id: int, service: Requirements
) -> RequirementOutput:
    return RequirementOutput.model_validate(service.get(project_id, requirement_id))


@router.get('/graph')
def graph_data(
    project_id: int,
    service: Reports,
    requirement_id: Annotated[int | None, Query(gt=0)] = None,
    full: bool = False,
) -> dict:
    nodes, links = service.graph(project_id, requirement_id, full)
    return {'requirements': nodes, 'links': links}


@router.get('/matrix', response_model=MatrixOutput)
def get_graph_data(project_id: int, service: Reports) -> MatrixOutput:
    # Sparse full-project data for the existing graph, never N² DOM/data cells.
    report = service.report(project_id)
    return MatrixOutput(
        requirements=[RequirementOutput.model_validate(item) for item in report.requirements],
        matrix=report.matrix(),
        links=[LinkOutput.model_validate(item) for item in report.links],
    )


@router.get(
    '/export/matrix',
    response_class=FileResponse,
    responses={
        200: {'content': {XLSX_MEDIA_TYPE: {'schema': {'type': 'string', 'format': 'binary'}}}}
    },
)
def export_matrix(project_id: int, service: Reports) -> FileResponse:
    return MatrixFileResponse(service.export_matrix(project_id))
