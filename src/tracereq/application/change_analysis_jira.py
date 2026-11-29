"""Белый список полей Jira для анализа; чтение задач остаётся в JiraService."""

from tracereq.application.jira import JiraService
from tracereq.domain.change_analysis import ChangeJiraContext, ChangeJiraIssue


class JiraChangeContextReader:
    def __init__(self, service: JiraService, limit: int = 20) -> None:
        self._service = service
        self._limit = limit

    def load(self, project_id: int, requirement_id: int) -> ChangeJiraContext:
        result, total = self._service.analysis_issues(project_id, requirement_id, self._limit)
        return ChangeJiraContext(
            result.connected,
            tuple(
                ChangeJiraIssue(
                    item.key,
                    item.summary if item.available else None,
                    item.status if item.available else None,
                )
                for item in result.issues
            ),
            total,
        )
