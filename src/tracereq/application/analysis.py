"""Ручной анализ: проверка прав до чтения контекста и результата до возврата."""

from tracereq.application.analysis_ports import AnalysisContextReader, RequirementAnalyzer
from tracereq.application.authorization import AuthorizationService
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.analysis import (
    AnalysisReport,
    AnalysisResultRejected,
    apply_formal_facts,
    validate_analysis_quotes,
    validate_analysis_report,
)
from tracereq.domain.errors import InvalidInput


class AnalysisService:
    def __init__(
        self,
        uow: UnitOfWork,
        access: AuthorizationService,
        context: AnalysisContextReader,
        analyzer: RequirementAnalyzer,
    ) -> None:
        self._uow = uow
        self._access = access
        self._context = context
        self._analyzer = analyzer

    def analyze(self, project_id: int, requirement_id: int, revision_id: int) -> AnalysisReport:
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        # Read-only scenario: free the authorization connection before loading
        # a consistent context and before any external call.
        self._uow.rollback()
        request = self._context.load(project_id, requirement_id, revision_id)
        if (
            request.target.project_id,
            request.target.requirement_id,
            request.target.revision_id,
        ) != (project_id, requirement_id, revision_id):
            raise InvalidInput('Контекст не соответствует выбранной редакции требования')
        validate_analysis_quotes(project_id, request.sources, ())
        report = self._analyzer.analyze(request)
        try:
            validate_analysis_report(request, report)
        except InvalidInput:
            raise AnalysisResultRejected(
                'Результат ИИ не прошёл проверку источников или структуры. Повторите анализ.'
            ) from None
        # Project roles may have been revoked while the external model was running.
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        return apply_formal_facts(request, report)
