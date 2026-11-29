"""Ручной запуск и настройки; отчёт существует только в ответе текущего запроса."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from tracereq.application.analysis import AnalysisService
from tracereq.application.analysis_context import AnalysisContextPolicy
from tracereq.application.authorization import AuthorizationService
from tracereq.application.change_analysis import ChangeAnalysisService
from tracereq.application.change_analysis_jira import JiraChangeContextReader
from tracereq.application.jira import JiraService
from tracereq.domain.access import Permission
from tracereq.domain.analysis import (
    AnalysisConfiguration,
    AnalysisInput,
    AnalysisReport,
    AnalysisUnavailable,
)
from tracereq.domain.change_analysis import ChangeAnalysisInput, ChangeAnalysisReport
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


@router.get('/analysis-settings')
def get_settings(
    project_id: int, access: Authorization, uow: UowDependency
) -> AnalysisConfiguration:
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    return uow.analysis_settings.get(project_id)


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
    project_id: int, command: AnalysisSettingsInput, access: Authorization, uow: UowDependency
) -> AnalysisConfiguration:
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    configuration = AnalysisConfiguration(project_id, command.enabled, command.model)
    uow.analysis_settings.save(configuration)
    uow.commit()
    return configuration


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


def _context_reader(request: Request, fits: _Fits) -> SqlAlchemyAnalysisContextReader:
    state = request.app.state
    return SqlAlchemyAnalysisContextReader(
        state.session_factory,
        AnalysisContextPolicy(
            state.settings.analysis_context_limit,
            state.settings.analysis_context_max_bytes,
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


@router.post('/requirements/{requirement_id}/revisions/{revision_id}/analysis')
async def analyze(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    request: Request,
    principal: CurrentPrincipal,
    configuration: _Configuration,
) -> AnalysisReport:
    state = request.app.state

    def work() -> AnalysisReport:
        with SqlAlchemyUnitOfWork(state.session_factory) as uow:
            return AnalysisService(
                uow,
                AuthorizationService(uow, principal),
                _context_reader(request, _request_budget(request, configuration.model)),
                state.analysis_factory(configuration.model),
            ).analyze(project_id, requirement_id, revision_id)

    return await _execution.run(work, state.settings.analysis_timeout_seconds)


@router.post('/requirements/{requirement_id}/revisions/{revision_id}/change-analysis')
async def analyze_changes(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    request: Request,
    principal: CurrentPrincipal,
    configuration: _Configuration,
) -> ChangeAnalysisReport:
    state = request.app.state

    def work() -> ChangeAnalysisReport:
        with SqlAlchemyUnitOfWork(state.session_factory) as uow:
            access = AuthorizationService(uow, principal)
            jira = JiraService(uow, access, state.jira_provider, state.jira_cipher)
            fits = _request_budget(request, configuration.model)
            return ChangeAnalysisService(
                uow,
                access,
                _context_reader(request, fits),
                JiraChangeContextReader(jira, state.settings.analysis_jira_limit),
                lambda: state.change_analysis_factory(configuration.model),
                fits,
            ).analyze(project_id, requirement_id, revision_id)

    return await _execution.run(work, state.settings.analysis_timeout_seconds)
