"""Сценарии управления проектами."""

from collections.abc import Sequence

from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import CreateProject, UpdateProject
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission, ProjectRole
from tracereq.domain.entities import Project
from tracereq.domain.errors import Forbidden, NotFound


class ProjectService:
    def __init__(self, uow: UnitOfWork, access: AuthorizationService) -> None:
        self._uow = uow
        self._access = access

    def get(self, project_id: int) -> Project:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        project = self._uow.projects.get(project_id)
        if project is None:
            raise NotFound('Project not found')
        return project

    def list(self) -> list[Project]:
        if self._access.is_system_admin:
            return self._uow.projects.list()
        return self._uow.projects.list_for_member(self._access.actor.id)

    def permissions_for(self, projects: Sequence[Project]) -> dict[int, frozenset[Permission]]:
        return self._access.permissions_for_projects(projects)

    def roles_for(self, projects: Sequence[Project]) -> dict[int, frozenset[ProjectRole]]:
        return self._access.roles_for_projects(projects)

    def create(self, command: CreateProject) -> Project:
        if not self._access.can_create_projects():
            raise Forbidden('Право создания проектов выдаёт системный администратор')
        project = self._uow.projects.add(command.name, command.description.strip())
        self._uow.catalogs.seed(project.id)
        self._uow.memberships.add(project.id, self._access.actor.id)
        self._uow.commit()
        return project

    def update(self, project_id: int, command: UpdateProject) -> Project:
        self._access.require(project_id, Permission.EDIT_PROJECT)
        self.get(project_id)
        fields = command.model_dump(exclude_unset=True)
        if 'description' in fields:
            fields['description'] = fields['description'].strip()
        project = self._uow.projects.update(project_id, fields)
        self._uow.commit()
        return project

    def delete(self, project_id: int) -> None:
        self._access.require(project_id, Permission.DELETE_PROJECT)
        self.get(project_id)
        ids = []
        for requirement_id in self._uow.requirements.ids_for_project(project_id):
            try:
                self._uow.requirements.lock(project_id, requirement_id, include_archived=True)
            except NotFound:
                # An expired archive may have been removed since the ID lookup.
                continue
            ids.append(requirement_id)
        self._uow.links.delete_for_requirements(ids)
        self._uow.history.delete_for_requirements(ids)
        self._uow.jira.delete_for_project(project_id)
        self._uow.requirements.delete_for_project(project_id)
        self._uow.projects.delete(project_id)
        self._uow.commit()
