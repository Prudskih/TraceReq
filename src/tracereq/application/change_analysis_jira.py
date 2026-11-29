"""Белый список полей Jira для анализа; чтение задач остаётся в JiraService."""

from tracereq.application.jira import JiraService
from tracereq.domain.change_analysis import ChangeJiraContext, ChangeJiraIssue


class JiraChangeContextReader:
    def __init__(self, service: JiraService) -> None:
        self._service = service

    def load(self, project_id: int, requirement_id: int) -> ChangeJiraContext:
        result = self._service.issues(project_id, requirement_id)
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
        )
