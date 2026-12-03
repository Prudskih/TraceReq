from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tracereq.application.authorization import AuthorizationService
from tracereq.domain.access import Permission
from tracereq.domain.errors import Forbidden
from tracereq.web.dependencies import (
    Authorization,
    CurrentPrincipal,
    OptionalPrincipal,
    Projects,
    Requirements,
    UowDependency,
)
from tracereq.web.roles import PROJECT_ROLE_LABELS

router = APIRouter(include_in_schema=False)


def project_navigation(project_id: int, access: AuthorizationService) -> dict[str, object]:
    assigned = access.project_roles(project_id)
    labels = [label for role, label in PROJECT_ROLE_LABELS.items() if role in assigned]
    if access.is_system_admin:
        labels.insert(0, 'Системный администратор')
    return {'permissions': access.permissions(project_id), 'project_role_labels': labels}


@router.get('/', response_class=HTMLResponse)
def index(request: Request, principal: OptionalPrincipal, uow: UowDependency) -> HTMLResponse:
    can_create = bool(principal and AuthorizationService(uow, principal).can_create_projects())
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='projects.html' if principal else 'login.html',
        context={
            'principal': principal,
            'can_create_projects': can_create,
            'role_labels': {role.value: label for role, label in PROJECT_ROLE_LABELS.items()},
        },
    )


@router.get('/project/{project_id}', response_class=HTMLResponse)
def project_home(
    project_id: int,
    request: Request,
    service: Projects,
    principal: CurrentPrincipal,
    access: Authorization,
) -> HTMLResponse:
    project = service.get(project_id)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='index.html',
        context={
            'project': project,
            'principal': principal,
            **project_navigation(project_id, access),
            'creation_roles': access.creation_roles(project_id),
            'role_labels': {role.value: label for role, label in PROJECT_ROLE_LABELS.items()}
            | {'system_admin': 'Системный администратор'},
            'current_view': request.query_params.get('view', 'grid'),
        },
    )


@router.get('/project/{project_id}/graph', response_class=HTMLResponse)
def full_graph_page(
    project_id: int,
    request: Request,
    service: Projects,
    principal: CurrentPrincipal,
    access: Authorization,
) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='graph.html',
        context={
            'project': service.get(project_id),
            'principal': principal,
            **project_navigation(project_id, access),
            'current_view': 'mindmap',
        },
    )


@router.get('/project/{project_id}/archive', response_class=HTMLResponse)
def project_archive(
    project_id: int,
    request: Request,
    service: Projects,
    requirements: Requirements,
    principal: CurrentPrincipal,
    access: Authorization,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Response:
    page_size = 50
    items, total = requirements.archive_page(project_id, page_size, offset)
    if offset and not items:
        return RedirectResponse(request.url.replace_query_params(offset=0))
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='requirement_archive.html',
        context={
            'project': service.get(project_id),
            'principal': principal,
            **project_navigation(project_id, access),
            'items': [(item, requirements.can_restore(item)) for item in items],
            'previous_offset': max(0, offset - page_size) if offset > 0 else None,
            'next_offset': offset + page_size if offset + page_size < total else None,
        },
    )


@router.get('/project/{project_id}/requirements/new', response_class=HTMLResponse)
def new_requirement_page(
    project_id: int,
    request: Request,
    service: Projects,
    principal: CurrentPrincipal,
    access: Authorization,
) -> HTMLResponse:
    project = service.get(project_id)
    if not access.creation_roles(project_id):
        raise Forbidden('Недостаточно прав для создания требования')
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='index.html',
        context={
            'project': project,
            'principal': principal,
            **project_navigation(project_id, access),
            'full_requirement': True,
            'new_requirement': True,
        },
    )


@router.get('/project/{project_id}/requirements/{requirement_id}', response_class=HTMLResponse)
def requirement_page(
    project_id: int,
    requirement_id: int,
    request: Request,
    service: Projects,
    requirements: Requirements,
    principal: CurrentPrincipal,
    access: Authorization,
) -> HTMLResponse:
    requirement = requirements.get(project_id, requirement_id)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='index.html',
        context={
            'project': service.get(project_id),
            'principal': principal,
            **project_navigation(project_id, access),
            'full_requirement': True,
            'requirement_id': requirement.id,
        },
    )


@router.get('/project/{project_id}/approval-decisions', response_class=HTMLResponse)
def batch_decision_page(
    project_id: int,
    request: Request,
    service: Projects,
    principal: CurrentPrincipal,
    access: Authorization,
) -> HTMLResponse:
    access.require(project_id, Permission.DECIDE_APPROVAL)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='batch_decision.html',
        context={
            'project': service.get(project_id),
            'principal': principal,
            **project_navigation(project_id, access),
        },
    )


@router.get('/project/{project_id}/members', response_class=HTMLResponse)
def project_members(
    project_id: int,
    request: Request,
    service: Projects,
    principal: CurrentPrincipal,
    access: Authorization,
) -> HTMLResponse:
    access.require(project_id, Permission.MANAGE_MEMBERS)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='members.html',
        context={
            'project': service.get(project_id),
            'principal': principal,
            **project_navigation(project_id, access),
            'can_assign_roles': Permission.ASSIGN_ROLES in access.permissions(project_id),
            'role_options': [
                {'value': role.value, 'label': label} for role, label in PROJECT_ROLE_LABELS.items()
            ],
        },
    )


@router.get('/administration/users', response_class=HTMLResponse)
@router.get('/administration/settings', response_class=HTMLResponse)
def administration(
    request: Request, principal: CurrentPrincipal, access: Authorization
) -> HTMLResponse:
    access.require_admin()
    return request.app.state.templates.TemplateResponse(
        request=request, name='users.html', context={'principal': principal}
    )


@router.get('/project/{project_id}/catalogs', response_class=HTMLResponse)
def project_catalogs(
    project_id: int,
    request: Request,
    service: Projects,
    principal: CurrentPrincipal,
    access: Authorization,
) -> HTMLResponse:
    access.require(project_id, Permission.MANAGE_CATALOGS)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='catalogs.html',
        context={
            'project': service.get(project_id),
            'principal': principal,
            **project_navigation(project_id, access),
        },
    )


@router.get('/project/{project_id}/settings', response_class=HTMLResponse)
def project_settings(
    project_id: int,
    request: Request,
    service: Projects,
    principal: CurrentPrincipal,
    access: Authorization,
) -> HTMLResponse:
    access.require(project_id, Permission.EDIT_PROJECT)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name='project_settings.html',
        context={
            'project': service.get(project_id),
            'principal': principal,
            'opencode_configured': bool(request.app.state.settings.opencode_base_url.strip()),
            **project_navigation(project_id, access),
        },
    )
