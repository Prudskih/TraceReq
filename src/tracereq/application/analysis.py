"""Ручной анализ: проверка прав до чтения контекста и результата до возврата."""

from collections.abc import Callable
from dataclasses import replace

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.application.analysis_ports import AnalysisContextReader, RequirementAnalyzer
from tracereq.application.analysis_timing import analysis_stage
from tracereq.application.authorization import AuthorizationService
from tracereq.application.git_analysis import GitAnalysisContext
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.analysis import AnalysisInput, AnalysisReport
from tracereq.domain.errors import InvalidInput


class AnalysisService:
    def __init__(
        self,
        uow: UnitOfWork,
        access: AuthorizationService,
        context: AnalysisContextReader,
        analyzer: RequirementAnalyzer,
        git: GitAnalysisContext | None = None,
        fits: Callable[[AnalysisInput], bool] | None = None,
    ) -> None:
        self._uow = uow
        self._access = access
        self._context = context
        self._analyzer = analyzer
        self._git, self._fits = git, fits

    def analyze(
        self,
        project_id: int,
        requirement_id: int,
        revision_id: int,
        branches: dict[int, str | None] | None = None,
    ) -> AnalysisReport:
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        # Read-only scenario: free the authorization connection before loading
        # a consistent context and before any external call.
        self._uow.rollback()
        with analysis_stage('context'):
            request = self._context.load(project_id, requirement_id, revision_id)
        if (
            request.target.project_id,
            request.target.requirement_id,
            request.target.revision_id,
        ) != (project_id, requirement_id, revision_id):
            raise InvalidInput('Контекст не соответствует выбранной редакции требования')
        git_scope = None
        if self._git is not None and self._fits is not None:
            self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
            request, git_scope = self._git.enrich(project_id, request, branches, self._fits)
            self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
            self._uow.rollback()
        remaining_analysis_time()
        report = self._analyzer.analyze(request)
        remaining_analysis_time()
        # Project roles may have been revoked while the external model was running.
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        return replace(report, git=git_scope)
