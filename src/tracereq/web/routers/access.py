"""HTTP-интерфейс управления членством, ролями и правом создавать проекты."""

from fastapi import APIRouter

from tracereq.application.commands import (
    AddProjectMember,
    AssignProjectRoles,
    SetProjectCreationGrant,
)
from tracereq.domain.access import ProjectMember
from tracereq.domain.identity import User
from tracereq.web.dependencies import Authorization, Members
from tracereq.web.schemas import (
    MessageOutput,
    ProjectMemberOutput,
    UserCreationAccessOutput,
    UserOutput,
)

router = APIRouter(tags=['Access'])


@router.get('/access')
def access_summary(access: Authorization) -> dict[str, bool]:
    return {
        'is_system_admin': access.is_system_admin,
        'can_create_projects': access.can_create_projects(),
    }


@router.get('/users', response_model=list[UserCreationAccessOutput])
def users(service: Members) -> list[UserCreationAccessOutput]:
    users = service.users()
    grants = service.creation_grants()
    return [
        UserCreationAccessOutput(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            can_create_projects=user.id in grants,
        )
        for user in users
    ]


@router.put('/users/{user_id}/project-creation', response_model=MessageOutput)
def set_project_creation(
    user_id: int, command: SetProjectCreationGrant, service: Members
) -> MessageOutput:
    service.set_creation_grant(user_id, command.allowed)
    return MessageOutput(message='Project creation permission updated')


@router.get('/projects/{project_id}/members', response_model=list[ProjectMemberOutput])
def members(project_id: int, service: Members) -> list[ProjectMember]:
    return service.list_members(project_id)


@router.get('/projects/{project_id}/member-candidates', response_model=list[UserOutput])
def candidates(project_id: int, service: Members) -> list[User]:
    return service.candidates(project_id)


@router.post('/projects/{project_id}/members', response_model=MessageOutput, status_code=201)
def add_member(project_id: int, command: AddProjectMember, service: Members) -> MessageOutput:
    service.add(project_id, command.user_id, command.roles)
    return MessageOutput(message='Project member added')


@router.delete('/projects/{project_id}/members/{user_id}', response_model=MessageOutput)
def remove_member(project_id: int, user_id: int, service: Members) -> MessageOutput:
    service.remove(project_id, user_id)
    return MessageOutput(message='Project member removed')


@router.put('/projects/{project_id}/members/{user_id}/roles', response_model=MessageOutput)
def assign_roles(
    project_id: int, user_id: int, command: AssignProjectRoles, service: Members
) -> MessageOutput:
    service.set_roles(project_id, user_id, command.roles)
    return MessageOutput(message='Project roles updated')
