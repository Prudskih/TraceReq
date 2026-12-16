"""Только проектная конфигурация; результаты и история запусков не хранятся."""

from sqlalchemy.orm import Session

from tracereq.domain.analysis import AnalysisConfiguration
from tracereq.infrastructure.persistence.models import AnalysisSettingsRow


class SqlAlchemyAnalysisSettingsRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, project_id: int) -> AnalysisConfiguration:
        row = self._session.get(AnalysisSettingsRow, project_id)
        return (
            AnalysisConfiguration(
                project_id,
                row.enabled,
                row.model,
                row.context_limit,
                row.context_max_bytes,
                tuple(tuple(group) for group in row.glossary or ()),
            )
            if row is not None
            else AnalysisConfiguration(project_id)
        )

    def save(self, configuration: AnalysisConfiguration) -> None:
        row = self._session.get(AnalysisSettingsRow, configuration.project_id)
        if row is None:
            row = AnalysisSettingsRow(project_id=configuration.project_id)
            self._session.add(row)
        row.enabled = configuration.enabled
        row.model = configuration.model
        row.context_limit = configuration.context_limit
        row.context_max_bytes = configuration.context_max_bytes
        row.glossary = [list(group) for group in configuration.glossary]
