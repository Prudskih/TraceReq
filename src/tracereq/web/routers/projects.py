from fastapi import APIRouter

from tracereq.application.commands import CreateProject, UpdateProject
from tracereq.web.dependencies import Projects
from tracereq.web.schemas import MessageOutput, ProjectOutput

router = APIRouter(prefix='/projects', tags=['Projects'])


@router.get('', response_model=list[ProjectOutput])
def list_projects(service: Projects) -> list[ProjectOutput]:
    projects = service.list()
    permissions = service.permissions_for(projects)
    roles = service.roles_for(projects)
    return [
        ProjectOutput.model_validate(project).model_copy(
            update={'permissions': permissions[project.id], 'roles': roles[project.id]}
        )
        for project in projects
        if project.id in permissions
    ]


@router.post('', response_model=ProjectOutput, status_code=201)
def create_project(command: CreateProject, service: Projects) -> ProjectOutput:
    project = service.create(command)
    return ProjectOutput.model_validate(project).model_copy(
        update={'permissions': service.permissions_for([project]).get(project.id, frozenset())}
    )


@router.put('/{project_id}', response_model=ProjectOutput)
def update_project(project_id: int, command: UpdateProject, service: Projects) -> ProjectOutput:
    project = service.update(project_id, command)
    return ProjectOutput.model_validate(project).model_copy(
        update={'permissions': service.permissions_for([project]).get(project.id, frozenset())}
    )


@router.delete('/{project_id}', response_model=MessageOutput)
def delete_project(project_id: int, service: Projects) -> MessageOutput:
    service.delete(project_id)
    return MessageOutput(message='Project deleted successfully')
