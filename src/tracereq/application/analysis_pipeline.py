"""Два независимых вызова: анализатор предлагает, проверяющий формирует итог."""

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.application.analysis_ports import AnalysisReviewer, RequirementAnalyzer
from tracereq.application.analysis_timing import analysis_stage
from tracereq.application.change_analysis_ports import ChangeAnalyzer, ChangeReviewer
from tracereq.domain.analysis import (
    AnalysisInput,
    AnalysisReport,
    AnalysisResultRejected,
    apply_formal_facts,
    validate_analysis_quotes,
    validate_analysis_report,
)
from tracereq.domain.change_analysis import (
    ChangeAnalysisInput,
    ChangeAnalysisReport,
    finalize_change_report,
    validate_change_input,
    validate_change_report,
)
from tracereq.domain.errors import InvalidInput


def _checked(request: AnalysisInput, report: AnalysisReport) -> AnalysisReport:
    try:
        validate_analysis_report(request, report)
    except InvalidInput:
        raise AnalysisResultRejected(
            'Отчёт ИИ не прошёл проверку структуры и источников.'
        ) from None
    return apply_formal_facts(request, report)


class ReviewedRequirementAnalyzer:
    def __init__(self, analyzer: RequirementAnalyzer, reviewer: AnalysisReviewer) -> None:
        self._analyzer = analyzer
        self._reviewer = reviewer

    def analyze(self, request: AnalysisInput) -> AnalysisReport:
        validate_analysis_quotes(request.target.project_id, request.sources, ())
        remaining_analysis_time()
        with analysis_stage('analyzer'):
            preliminary = self._analyzer.analyze(request)
        remaining_analysis_time()
        candidate = _checked(request, preliminary)
        remaining_analysis_time()
        with analysis_stage('reviewer'):
            reviewed = self._reviewer.review(request, candidate)
        return _checked(request, reviewed)


def _checked_change(
    request: ChangeAnalysisInput, report: ChangeAnalysisReport
) -> ChangeAnalysisReport:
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
        remaining_analysis_time()
        with analysis_stage('analyzer'):
            preliminary = self._analyzer.analyze(request)
        remaining_analysis_time()
        candidate = _checked_change(request, preliminary)
        remaining_analysis_time()
        with analysis_stage('reviewer'):
            reviewed = self._reviewer.review(request, candidate)
        return _checked_change(request, reviewed)
