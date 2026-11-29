"""Порты чтения снимков, ограниченных данных Jira и двух этапов анализа."""

from typing import Protocol

from tracereq.domain.change_analysis import (
    ChangeAnalysisInput,
    ChangeAnalysisReport,
    ChangeJiraContext,
)


class ChangeContextReader(Protocol):
    def load_changes(
        self, project_id: int, requirement_id: int, revision_id: int
    ) -> ChangeAnalysisInput: ...


class ChangeJiraReader(Protocol):
    def load(self, project_id: int, requirement_id: int) -> ChangeJiraContext: ...


class ChangeAnalyzer(Protocol):
    def analyze(self, request: ChangeAnalysisInput) -> ChangeAnalysisReport: ...


class ChangeReviewer(Protocol):
    def review(
        self, request: ChangeAnalysisInput, candidate: ChangeAnalysisReport
    ) -> ChangeAnalysisReport: ...
