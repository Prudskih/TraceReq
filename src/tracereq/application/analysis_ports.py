"""Контекст и внешняя модель отделены от сценария проверки результата."""

from typing import Protocol

from tracereq.domain.analysis import AnalysisConfiguration, AnalysisInput, AnalysisReport


class AnalysisSettingsRepository(Protocol):
    def get(self, project_id: int) -> AnalysisConfiguration: ...
    def save(self, configuration: AnalysisConfiguration) -> None: ...


class AnalysisContextReader(Protocol):
    def load(self, project_id: int, requirement_id: int, revision_id: int) -> AnalysisInput:
        """Вернуть полностью загруженные снимки и закрыть читающую транзакцию."""
        ...


class RequirementAnalyzer(Protocol):
    def analyze(self, request: AnalysisInput) -> AnalysisReport: ...


class AnalysisReviewer(Protocol):
    def review(self, request: AnalysisInput, candidate: AnalysisReport) -> AnalysisReport:
        """Проверить исходники и предварительный отчёт; вернуть окончательный отчёт."""
        ...
