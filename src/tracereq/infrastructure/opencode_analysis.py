"""Преобразование отчёта о требовании в структурированный результат OpenCode."""

import httpx

from tracereq.domain.analysis import AnalysisInput, AnalysisReport, AnalysisResultRejected
from tracereq.infrastructure.analysis_format import ReportPayload
from tracereq.infrastructure.opencode_prompt import checked_report_data, prompt
from tracereq.infrastructure.opencode_transport import (
    OpenCodeAnalysisConfig as OpenCodeAnalysisConfig,
)
from tracereq.infrastructure.opencode_transport import OpenCodeTextGenerator


class OpenCodeRequirementAnalyzer:
    def __init__(
        self, config: OpenCodeAnalysisConfig, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._budget = config.request_budget
        self._generator = OpenCodeTextGenerator(config, transport)

    def analyze(self, request: AnalysisInput) -> AnalysisReport:
        self._budget.require(request)
        return self._generate(prompt(request))

    def review(self, request: AnalysisInput, candidate: AnalysisReport) -> AnalysisReport:
        data = checked_report_data(
            candidate, self._budget.max_preliminary_bytes, has_code=bool(request.code)
        )
        return self._generate(prompt(request, data))

    def _generate(self, text: str) -> AnalysisReport:
        output = self._generator.generate(text)
        try:
            return ReportPayload.model_validate_json(output, strict=True).to_domain()
        except ValueError:
            raise AnalysisResultRejected('OpenCode вернул некорректную структуру отчёта.') from None
