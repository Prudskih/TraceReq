"""Преобразование отчёта о влиянии в структурированный результат OpenCode."""

import httpx

from tracereq.domain.analysis import AnalysisResultRejected
from tracereq.domain.change_analysis import ChangeAnalysisInput, ChangeAnalysisReport
from tracereq.infrastructure.change_analysis_format import ChangeReportPayload
from tracereq.infrastructure.opencode_prompt import checked_report_data, prompt
from tracereq.infrastructure.opencode_transport import OpenCodeAnalysisConfig, OpenCodeTextGenerator


class OpenCodeChangeAnalyzer:
    def __init__(
        self, config: OpenCodeAnalysisConfig, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._budget = config.request_budget
        self._generator = OpenCodeTextGenerator(config, transport)

    def analyze(self, request: ChangeAnalysisInput) -> ChangeAnalysisReport:
        self._budget.require(request)
        return self._generate(prompt(request))

    def review(
        self, request: ChangeAnalysisInput, candidate: ChangeAnalysisReport
    ) -> ChangeAnalysisReport:
        data = checked_report_data(
            candidate, self._budget.max_preliminary_bytes, has_code=bool(request.code)
        )
        return self._generate(prompt(request, data))

    def _generate(self, text: str) -> ChangeAnalysisReport:
        output = self._generator.generate(text)
        try:
            return ChangeReportPayload.model_validate_json(output, strict=True).to_domain()
        except ValueError:
            raise AnalysisResultRejected('OpenCode вернул некорректную структуру отчёта.') from None
