"""HTTP-контракты Jira; публичные ответы никогда не содержат OAuth-токенов."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import RedirectResponse

from tracereq.application.jira import JiraService
from tracereq.application.jira_commands import ConnectJira, LinkJiraIssue
from tracereq.domain.jira import JiraIssueList
from tracereq.web.dependencies import Authorization, CurrentPrincipal, UowDependency

router = APIRouter(prefix='/projects/{project_id}', tags=['Jira'])
oauth_router = APIRouter(prefix='/auth/jira', include_in_schema=False)


def service(request: Request, uow: UowDependency, access: Authorization) -> JiraService:
    return JiraService(uow, access, request.app.state.jira_provider, request.app.state.jira_cipher)


Jira = Annotated[JiraService, Depends(service)]


@router.get('/jira')
def connection(project_id: int, request: Request, jira: Jira, access: Authorization) -> dict:
    access.require_admin()
    current = jira.connection(project_id)
    config = request.app.state.settings
    return {
        'configured': bool(
            config.jira_client_id
            and config.jira_client_secret.get_secret_value()
            and config.jira_token_key.get_secret_value()
        ),
        'connected': current is not None,
        'site_url': current.remote.site_url if current else None,
        'project_key': current.remote.project_key if current else None,
    }


@router.post('/jira/connect')
def connect(
    project_id: int, command: ConnectJira, principal: CurrentPrincipal, jira: Jira
) -> dict[str, str]:
    return {
        'authorization_url': jira.start(
            project_id, command.site_url, command.project_key, principal.session.token_digest
        )
    }


@oauth_router.get('/callback')
def callback(
    principal: CurrentPrincipal,
    jira: Jira,
    state: Annotated[str, Query(min_length=1, max_length=200)],
    code: Annotated[str | None, Query(max_length=4096)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
) -> RedirectResponse:
    project_id = jira.complete(
        state, code, principal.session.token_digest, denied=error is not None
    )
    return RedirectResponse(f'/project/{project_id}/settings?jira=connected', status_code=303)


@router.get('/requirements/{requirement_id}/jira', response_model=JiraIssueList)
def issues(project_id: int, requirement_id: int, jira: Jira) -> JiraIssueList:
    return jira.issues(project_id, requirement_id)


@router.post('/requirements/{requirement_id}/jira', status_code=201)
def add(project_id: int, requirement_id: int, command: LinkJiraIssue, jira: Jira) -> dict[str, str]:
    jira.add(project_id, requirement_id, command.issue_key)
    return {'message': 'Задача привязана'}


@router.delete('/requirements/{requirement_id}/jira/{issue_id}', status_code=204)
def remove(
    project_id: int,
    requirement_id: int,
    issue_id: Annotated[str, Path(pattern=r'^[0-9]+$', max_length=100)],
    jira: Jira,
) -> Response:
    jira.remove(project_id, requirement_id, issue_id)
    return Response(status_code=204)
