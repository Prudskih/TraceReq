"""Подготовка данных трассировки и передача их файловому адаптеру."""

from contextlib import AbstractContextManager

from tracereq.application.authorization import AuthorizationService
from tracereq.application.ports import ExportArtifact, ReportExporter, UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.entities import Link, TraceabilityReport
from tracereq.domain.errors import NotFound
from tracereq.domain.matrix import GraphNode, MatrixArea


class ReportService:
    def __init__(
        self, uow: UnitOfWork, exporter: ReportExporter, access: AuthorizationService
    ) -> None:
        self._uow = uow
        self._exporter = exporter
        self._access = access

    def _project_snapshot(self, project_id: int) -> AbstractContextManager[None]:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        self._uow.rollback()
        return self._uow.read_snapshot()

    def report(self, project_id: int) -> TraceabilityReport:
        with self._project_snapshot(project_id):
            if self._uow.projects.get(project_id) is None:
                raise NotFound('Project not found')
            return TraceabilityReport(
                self._uow.requirements.list(project_id),
                self._uow.links.list_for_project(project_id),
            )

    def export_matrix(self, project_id: int) -> ExportArtifact:
        self._access.require(project_id, Permission.EXPORT_MATRIX)
        # These are read-only request scenarios. Release the authorization
        # connection before opening the consistent read snapshot (also for a
        # one-connection pool); no DB connection is held during file delivery.
        self._uow.rollback()
        with self._uow.matrix_snapshot(project_id) as matrix:
            return self._exporter.export_matrix(matrix)

    def graph_search(self, project_id: int, search: str) -> list[GraphNode]:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        return self._uow.requirements.graph_nodes(project_id, limit=25, search=search.strip())

    def graph(
        self, project_id: int, requirement_id: int | None, full: bool
    ) -> tuple[list[GraphNode], list[Link]]:
        with self._project_snapshot(project_id):
            if full:
                nodes = self._uow.requirements.graph_nodes(project_id)
                return nodes, self._uow.links.list_for_project(project_id)
            return self._local_graph(project_id, requirement_id)

    def _local_graph(
        self, project_id: int, requirement_id: int | None
    ) -> tuple[list[GraphNode], list[Link]]:
        first = self._uow.requirements.graph_nodes(
            project_id, [requirement_id] if requirement_id is not None else None, limit=1
        )
        if not first:
            if requirement_id is not None:
                raise NotFound('Requirement not found')
            return [], []
        links = self._uow.links.list_for_requirements([first[0].id])
        ids = (
            {first[0].id}
            | {link.source_requirement_id for link in links}
            | {link.target_requirement_id for link in links}
        )
        return self._uow.requirements.graph_nodes(project_id, sorted(ids)), links

    def area(
        self,
        project_id: int,
        row_offset: int,
        column_offset: int,
        size: int,
        row_type_id: int | None = None,
        column_type_id: int | None = None,
        group_by_type: bool = False,
    ) -> MatrixArea:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        self._uow.rollback()
        return self._uow.matrix_area(
            project_id, row_offset, column_offset, size, row_type_id, column_type_id, group_by_type
        )
