"""Ручной запуск и настройки; отчёт существует только в ответе текущего запроса."""

from collections.abc import Callable
from dataclasses import asdict
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from tracereq.application.analysis import AnalysisService
from tracereq.application.analysis_context import AnalysisContextPolicy, ContextPreview
from tracereq.application.analysis_deadline import analysis_deadline
from tracereq.application.authorization import AuthorizationService
from tracereq.application.change_analysis import ChangeAnalysisService
from tracereq.application.change_analysis_jira import JiraChangeContextReader
from tracereq.application.git_analysis import GitAnalysisContext
from tracereq.application.jira import JiraService
from tracereq.application.revision_matcher import validate_glossary
from tracereq.domain.access import Permission
from tracereq.domain.analysis import (
    AnalysisConfiguration,
    AnalysisInput,
    AnalysisReport,
    AnalysisUnavailable,
)
from tracereq.domain.change_analysis import ChangeAnalysisInput, ChangeAnalysisReport
from tracereq.domain.errors import InvalidInput
from tracereq.infrastructure.opencode_prompt import OpenCodeRequestBudget
from tracereq.infrastructure.persistence.analysis import SqlAlchemyAnalysisContextReader
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.web.analysis_execution import AnalysisExecution
from tracereq.web.dependencies import Authorization, CurrentPrincipal, UowDependency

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
_Fits = Callable[[AnalysisInput | ChangeAnalysisInput], bool]


def _context_reader(
    request: Request, fits: _Fits, config: AnalysisConfiguration
) -> SqlAlchemyAnalysisContextReader:
    state = request.app.state
    limit = state.settings.analysis_context_limit
    size = state.settings.analysis_context_max_bytes
    return SqlAlchemyAnalysisContextReader(
        state.session_factory,
        AnalysisContextPolicy(
            min(limit, config.context_limit or limit),
            min(size, config.context_max_bytes or size),
            config.glossary,
        ),
        fits,
    )


def _request_budget(request: Request, model: str) -> _Fits:
    settings = request.app.state.settings
    budget = OpenCodeRequestBudget(
        'openai',
        model,
        settings.analysis_request_max_bytes,
        settings.analysis_preliminary_max_bytes,
    )
    return budget.fits


def _git_context(request: Request, uow: SqlAlchemyUnitOfWork) -> GitAnalysisContext:
    state = request.app.state
    return GitAnalysisContext(
        uow, state.git_provider, state.git_cipher, state.settings.analysis_git_timeout_seconds
    )


@router.get('/requirements/{requirement_id}/revisions/{revision_id}/analysis-preview')
def preview(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    request: Request,
    access: Authorization,
    uow: UowDependency,
) -> ContextPreview:
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    configuration = uow.analysis_settings.get(project_id)
    uow.rollback()
    fits = _request_budget(request, configuration.model)
    with analysis_deadline(monotonic() + request.app.state.settings.analysis_timeout_seconds):
        result = _context_reader(request, fits, configuration).preview(
            project_id, requirement_id, revision_id
        )
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    return result


@router.post('/requirements/{requirement_id}/revisions/{revision_id}/analysis')
async def analyze(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    request: Request,
    principal: CurrentPrincipal,
    configuration: _Configuration,
    command: AnalysisRunInput | None = None,
) -> AnalysisReport:
    state = request.app.state
    branches = command.branches() if command is not None else None

    def work() -> AnalysisReport:
        with SqlAlchemyUnitOfWork(state.session_factory) as uow:
            fits = _request_budget(request, configuration.model)
            return AnalysisService(
                uow,
                AuthorizationService(uow, principal),
                _context_reader(request, fits, configuration),
                state.analysis_factory(configuration.model),
                _git_context(request, uow),
                fits,
            ).analyze(project_id, requirement_id, revision_id, branches)

    return await _execution.run(work, state.settings.analysis_timeout_seconds)


@router.post('/requirements/{requirement_id}/revisions/{revision_id}/change-analysis')
async def analyze_changes(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    request: Request,
    principal: CurrentPrincipal,
    configuration: _Configuration,
    command: AnalysisRunInput | None = None,
) -> ChangeAnalysisReport:
    state = request.app.state
    branches = command.branches() if command is not None else None

    def work() -> ChangeAnalysisReport:
        with SqlAlchemyUnitOfWork(state.session_factory) as uow:
            access = AuthorizationService(uow, principal)
            jira = JiraService(uow, access, state.jira_provider, state.jira_cipher)
            fits = _request_budget(request, configuration.model)
            return ChangeAnalysisService(
                uow,
                access,
                _context_reader(request, fits, configuration),
                JiraChangeContextReader(jira, state.settings.analysis_jira_limit),
                lambda: state.change_analysis_factory(configuration.model),
                fits,
                _git_context(request, uow),
            ).analyze(project_id, requirement_id, revision_id, branches)

    return await _execution.run(work, state.settings.analysis_timeout_seconds)
