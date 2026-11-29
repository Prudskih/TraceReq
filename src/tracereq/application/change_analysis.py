"""Ручное сравнение: текущая действующая редакция → выбранная редакция."""

from collections.abc import Callable
from dataclasses import replace

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.application.authorization import AuthorizationService
from tracereq.application.change_analysis_ports import (
    ChangeAnalyzer,
    ChangeContextReader,
    ChangeJiraReader,
)
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.change_analysis import (
    ChangeAnalysisInput,
    ChangeAnalysisReport,
    ChangeJiraIssue,
    validate_change_input,
)
from tracereq.domain.errors import InvalidInput


class ChangeAnalysisService:
    def __init__(
        self,
        uow: UnitOfWork,
        access: AuthorizationService,
        context: ChangeContextReader,
        jira: ChangeJiraReader,
        analyzer: Callable[[], ChangeAnalyzer],
        fits: Callable[[ChangeAnalysisInput], bool],
    ) -> None:
        self._uow, self._access = uow, access
        self._context, self._jira, self._analyzer = context, jira, analyzer
        self._fits = fits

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
        remaining_analysis_time()
        if not material.changed_fields:
            validate_change_input(material)
            self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
            return ChangeAnalysisReport(
                summary='Изменений нет',
                changes=(),
                requirement_impacts=(),
                jira_impacts=(),
                recommendations=(),
                baseline_revision_id=material.baseline.source.revision_id,
                proposed_revision_id=target.revision_id,
            )
        analyzer = self._analyzer()
        try:
            jira = self._jira.load(project_id, requirement_id)
        finally:
            self._uow.rollback()
        selected: tuple[ChangeJiraIssue, ...] = ()
        for issue in jira.issues:
            remaining_analysis_time()
            proposed = (*selected, issue)
            if self._fits(replace(material, jira=replace(jira, issues=proposed))):
                selected = proposed
        material = replace(material, jira=replace(jira, issues=selected))
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        self._uow.rollback()
        remaining_analysis_time()
        result = analyzer.analyze(material)
        remaining_analysis_time()
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        return result
