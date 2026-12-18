"""Ручной запуск и настройки; отчёт существует только в ответе текущего запроса."""

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from tracereq.application.analysis_context import ContextPreview
from tracereq.application.revision_matcher import validate_glossary
from tracereq.domain.access import Permission
from tracereq.domain.analysis import (
    AnalysisConfiguration,
    AnalysisReport,
    AnalysisUnavailable,
)
from tracereq.domain.change_analysis import ChangeAnalysisReport
from tracereq.domain.errors import InvalidInput
from tracereq.web.analysis_execution import AnalysisExecution
from tracereq.web.dependencies import (
    AnalysisDependency,
    Authorization,
    CurrentPrincipal,
    UowDependency,
)

router = APIRouter(prefix='/projects/{project_id}', tags=['Analysis'])
_execution = AnalysisExecution()


class AnalysisSettingsInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    enabled: bool
    model: str = Field(min_length=1, max_length=100, pattern=r'^[a-zA-Z0-9][a-zA-Z0-9._-]*$')
    context_limit: int | None = Field(default=None, ge=1, strict=True)
    context_max_bytes: int | None = Field(default=None, ge=1000, strict=True)
    glossary: tuple[
        Annotated[
            tuple[Annotated[str, Field(min_length=1, max_length=100)], ...],
            Field(min_length=2, max_length=10),
        ],
        ...,
    ] = Field(default=(), max_length=100)


class AnalysisSettingsOutput(AnalysisSettingsInput):
    project_id: int
    server_limit: int
    server_max_bytes: int


def _settings_output(request: Request, config: AnalysisConfiguration) -> AnalysisSettingsOutput:
    settings = request.app.state.settings
    return AnalysisSettingsOutput(
        **asdict(config),
        server_limit=settings.analysis_context_limit,
        server_max_bytes=settings.analysis_context_max_bytes,
    )


class GitBranchSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    repository_id: int = Field(gt=0)
    branch: str | None = Field(default=None, min_length=1, max_length=255)


class AnalysisRunInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    git_branches: list[GitBranchSelection] | None = None

    def branches(self) -> dict[int, str | None] | None:
        if self.git_branches is None:
            return None
        branches = {selection.repository_id: selection.branch for selection in self.git_branches}
        if len(branches) != len(self.git_branches):
            raise InvalidInput('Для каждого репозитория можно выбрать одну ветку.')
        return branches


@router.get('/analysis-settings')
def get_settings(
    project_id: int, request: Request, access: Authorization, uow: UowDependency
) -> AnalysisSettingsOutput:
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    return _settings_output(request, uow.analysis_settings.get(project_id))


@router.get('/analysis-settings/connection')
def check_connection(
    project_id: int, request: Request, access: Authorization, uow: UowDependency
) -> dict[str, bool | str]:
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    configuration = uow.analysis_settings.get(project_id)
    uow.rollback()
    request.app.state.check_analysis_connection(configuration.model)
    return {'available': True, 'model': configuration.model}


@router.put('/analysis-settings')
def save_settings(
    project_id: int,
    command: AnalysisSettingsInput,
    request: Request,
    access: Authorization,
    uow: UowDependency,
) -> AnalysisSettingsOutput:
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    settings = request.app.state.settings
    if command.context_limit and command.context_limit > settings.analysis_context_limit:
        raise InvalidInput('Число источников превышает серверный предел.')
    if (
        command.context_max_bytes
        and command.context_max_bytes > settings.analysis_context_max_bytes
    ):
        raise InvalidInput('Размер контекста превышает серверный предел.')
    validate_glossary(command.glossary)
    # An older client editing the model must not erase the project glossary or overrides.
    previous = uow.analysis_settings.get(project_id)
    fields = command.model_fields_set
    configuration = AnalysisConfiguration(
        project_id,
        command.enabled,
        command.model,
        command.context_limit if 'context_limit' in fields else previous.context_limit,
        command.context_max_bytes if 'context_max_bytes' in fields else previous.context_max_bytes,
        command.glossary if 'glossary' in fields else previous.glossary,
    )
    uow.analysis_settings.save(configuration)
    uow.commit()
    return _settings_output(request, configuration)


def _authorized_configuration(
    project_id: int, access: Authorization, uow: UowDependency
) -> AnalysisConfiguration:
    access.require(project_id, Permission.ANALYZE_REQUIREMENT)
    configuration = uow.analysis_settings.get(project_id)
    uow.rollback()
    if not configuration.enabled:
        raise AnalysisUnavailable('Анализ ИИ отключён администратором для этого проекта.')
    return configuration


_Configuration = Annotated[AnalysisConfiguration, Depends(_authorized_configuration)]


@router.get('/requirements/{requirement_id}/revisions/{revision_id}/analysis-preview')
def preview(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    scenarios: AnalysisDependency,
    access: Authorization,
    uow: UowDependency,
) -> ContextPreview:
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    configuration = uow.analysis_settings.get(project_id)
    uow.rollback()
    result = scenarios.preview(configuration, requirement_id, revision_id)
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    return result


@router.post('/requirements/{requirement_id}/revisions/{revision_id}/analysis')
async def analyze(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    principal: CurrentPrincipal,
    configuration: _Configuration,
    scenarios: AnalysisDependency,
    command: AnalysisRunInput | None = None,
) -> AnalysisReport:
    branches = command.branches() if command is not None else None

    def work() -> AnalysisReport:
        with scenarios.requirement(principal, configuration) as service:
            return service.analyze(project_id, requirement_id, revision_id, branches)

    return await _execution.run(
        work, scenarios.settings.analysis_timeout_seconds, project_id=project_id, kind='requirement'
    )


@router.post('/requirements/{requirement_id}/revisions/{revision_id}/change-analysis')
async def analyze_changes(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    principal: CurrentPrincipal,
    configuration: _Configuration,
    scenarios: AnalysisDependency,
    command: AnalysisRunInput | None = None,
) -> ChangeAnalysisReport:
    branches = command.branches() if command is not None else None

    def work() -> ChangeAnalysisReport:
        with scenarios.changes(principal, configuration) as service:
            return service.analyze(project_id, requirement_id, revision_id, branches)

    return await _execution.run(
        work, scenarios.settings.analysis_timeout_seconds, project_id=project_id, kind='changes'
    )
