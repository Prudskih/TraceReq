"""Два независимых вызова: анализатор предлагает, проверяющий формирует итог."""

from tracereq.application.analysis_ports import AnalysisReviewer, RequirementAnalyzer
from tracereq.domain.analysis import (
    AnalysisInput,
    AnalysisReport,
    AnalysisResultRejected,
    apply_formal_facts,
    validate_analysis_quotes,
    validate_analysis_report,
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
        candidate = _checked(request, self._analyzer.analyze(request))
        # No fallback to the preliminary result when the reviewer fails.
        return _checked(request, self._reviewer.review(request, candidate))
