"""Настройки подключений для администратора и список веток для аналитика."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from tracereq.application.git import GitService
from tracereq.domain.git import GitBranches, GitRepositorySettings
from tracereq.web.dependencies import Authorization, UowDependency

router = APIRouter(prefix='/projects/{project_id}', tags=['Git'])


class GitSettingsInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=500)
    username: str = Field(default='', max_length=200)
    token: SecretStr | None = Field(default=None, max_length=4096)


class GitRepositoryOption(BaseModel):
    id: int
    name: str


class GitSettingsOutput(GitRepositoryOption):
    url: str
    username: str
    has_token: bool


def _settings(item: GitRepositorySettings) -> GitSettingsOutput:
    return GitSettingsOutput(
        id=item.id,
        name=item.name,
        url=item.url,
        username=item.username,
        has_token=item.encrypted_token is not None,
    )


def _service(request: Request, access: Authorization, uow: UowDependency) -> GitService:
    state = request.app.state
    return GitService(
        uow,
        access,
        state.git_provider,
        state.git_cipher,
        state.settings.analysis_git_timeout_seconds,
    )


_Service = Annotated[GitService, Depends(_service)]


@router.get('/git-settings')
def get_settings(project_id: int, service: _Service) -> list[GitSettingsOutput]:
    return [_settings(item) for item in service.list(project_id, admin=True)]


@router.post('/git-settings', status_code=201)
def add_settings(
    project_id: int, command: GitSettingsInput, service: _Service
) -> GitSettingsOutput:
    return _settings(
        service.save(
            project_id,
            command.name,
            command.url,
            command.username,
            command.token.get_secret_value() if command.token is not None else None,
        )
    )


@router.put('/git-settings/{repository_id}')
def update_settings(
    project_id: int, repository_id: int, command: GitSettingsInput, service: _Service
) -> GitSettingsOutput:
    return _settings(
        service.save(
            project_id,
            command.name,
            command.url,
            command.username,
            command.token.get_secret_value() if command.token is not None else None,
            repository_id=repository_id,
            replace_token='token' in command.model_fields_set,
        )
    )


@router.delete('/git-settings/{repository_id}', status_code=204)
def delete_settings(project_id: int, repository_id: int, service: _Service) -> Response:
    service.delete(project_id, repository_id)
    return Response(status_code=204)


@router.get('/analysis-git')
def repositories(project_id: int, service: _Service) -> list[GitRepositoryOption]:
    return [GitRepositoryOption(id=item.id, name=item.name) for item in service.list(project_id)]


@router.get('/analysis-git/{repository_id}/branches')
def branches(project_id: int, repository_id: int, service: _Service) -> GitBranches:
    return service.branches(project_id, repository_id)
