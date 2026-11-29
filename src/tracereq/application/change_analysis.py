"""Ручное сравнение: текущая действующая редакция → выбранная редакция."""

from dataclasses import replace

from tracereq.application.authorization import AuthorizationService
from tracereq.application.change_analysis_ports import (
    ChangeAnalyzer,
    ChangeContextReader,
    ChangeJiraReader,
    ChangeReviewer,
)
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.analysis import AnalysisResultRejected
from tracereq.domain.change_analysis import (
    ChangeAnalysisInput,
    ChangeAnalysisReport,
    finalize_change_report,
    validate_change_input,
    validate_change_report,
)
from tracereq.domain.errors import InvalidInput


def _checked(request: ChangeAnalysisInput, report: ChangeAnalysisReport) -> ChangeAnalysisReport:
    try:
        validate_change_report(request, report)
    except InvalidInput:
        raise AnalysisResultRejected(
            'Отчёт о влиянии не прошёл проверку источников и структуры.'
        ) from None
    return finalize_change_report(request, report)


class ReviewedChangeAnalyzer:
    def __init__(self, analyzer: ChangeAnalyzer, reviewer: ChangeReviewer) -> None:
        self._analyzer, self._reviewer = analyzer, reviewer

    def analyze(self, request: ChangeAnalysisInput) -> ChangeAnalysisReport:
        validate_change_input(request)
        candidate = _checked(request, self._analyzer.analyze(request))
        return _checked(request, self._reviewer.review(request, candidate))


class ChangeAnalysisService:
    def __init__(
        self,
        uow: UnitOfWork,
        access: AuthorizationService,
        context: ChangeContextReader,
        jira: ChangeJiraReader,
        analyzer: ChangeAnalyzer,
    ) -> None:
        self._uow, self._access = uow, access
        self._context, self._jira, self._analyzer = context, jira, analyzer

    def analyze(
        self, project_id: int, requirement_id: int, revision_id: int
    ) -> ChangeAnalysisReport:
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        self._uow.rollback()
        material = self._context.load_changes(project_id, requirement_id, revision_id)
        target = material.proposed.source
        if (target.project_id, target.requirement_id, target.revision_id) != (
            project_id,
            requirement_id,
            revision_id,
        ):
            raise InvalidInput('Контекст не соответствует выбранной редакции')
        validate_change_input(material)
        try:
            jira = self._jira.load(project_id, requirement_id)
        finally:
            self._uow.rollback()
        material = replace(material, jira=jira)
        validate_change_input(material)
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        self._uow.rollback()
        result = _checked(material, self._analyzer.analyze(material))
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        return result
