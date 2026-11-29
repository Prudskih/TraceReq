"""Ручной запуск и настройки; отчёт существует только в ответе текущего запроса."""

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from tracereq.application.analysis import AnalysisService
from tracereq.application.analysis_context import AnalysisContextPolicy
from tracereq.application.change_analysis import ChangeAnalysisService
from tracereq.application.change_analysis_jira import JiraChangeContextReader
from tracereq.application.jira import JiraService
from tracereq.domain.access import Permission
from tracereq.domain.analysis import AnalysisConfiguration, AnalysisReport, AnalysisUnavailable
from tracereq.domain.change_analysis import ChangeAnalysisReport
from tracereq.infrastructure.persistence.analysis import SqlAlchemyAnalysisContextReader
from tracereq.web.dependencies import Authorization, UowDependency

router = APIRouter(prefix='/projects/{project_id}', tags=['Analysis'])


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
def check_connection(project_id: int, request: Request, access: Authorization) -> dict[str, bool]:
    access.require_admin()
    access.require(project_id, Permission.VIEW_PROJECT)
    request.app.state.check_analysis_connection()
    return {'available': True}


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


@router.post('/requirements/{requirement_id}/revisions/{revision_id}/analysis')
def analyze(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    request: Request,
    access: Authorization,
    uow: UowDependency,
) -> AnalysisReport:
    access.require(project_id, Permission.ANALYZE_REQUIREMENT)
    configuration = uow.analysis_settings.get(project_id)
    if not configuration.enabled:
        raise AnalysisUnavailable('Анализ ИИ отключён администратором для этого проекта.')
    analyzer = request.app.state.analysis_factory(configuration.model)
    return AnalysisService(
        uow,
        access,
        SqlAlchemyAnalysisContextReader(
            request.app.state.session_factory,
            AnalysisContextPolicy(
                request.app.state.settings.analysis_context_limit,
                request.app.state.settings.analysis_context_max_bytes,
            ),
        ),
        analyzer,
    ).analyze(project_id, requirement_id, revision_id)


@router.post('/requirements/{requirement_id}/revisions/{revision_id}/change-analysis')
def analyze_changes(
    project_id: int,
    requirement_id: int,
    revision_id: int,
    request: Request,
    access: Authorization,
    uow: UowDependency,
) -> ChangeAnalysisReport:
    access.require(project_id, Permission.ANALYZE_REQUIREMENT)
    configuration = uow.analysis_settings.get(project_id)
    if not configuration.enabled:
        raise AnalysisUnavailable('Анализ ИИ отключён администратором для этого проекта.')
    context = SqlAlchemyAnalysisContextReader(
        request.app.state.session_factory,
        AnalysisContextPolicy(
            request.app.state.settings.analysis_context_limit,
            request.app.state.settings.analysis_context_max_bytes,
        ),
    )
    jira = JiraService(uow, access, request.app.state.jira_provider, request.app.state.jira_cipher)
    return ChangeAnalysisService(
        uow,
        access,
        context,
        JiraChangeContextReader(jira),
        request.app.state.change_analysis_factory(configuration.model),
    ).analyze(project_id, requirement_id, revision_id)
