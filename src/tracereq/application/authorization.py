"""Единые правила доступа для прикладных сценариев и отображения возможностей UI."""

from collections.abc import Sequence
from dataclasses import dataclass

from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Membership, Permission, ProjectRole, permissions_for_roles
from tracereq.domain.entities import Project
from tracereq.domain.errors import Forbidden, NotFound
from tracereq.domain.identity import Principal, User


@dataclass(frozen=True, slots=True)
class ProjectAccess:
    project: Project
    roles: frozenset[ProjectRole]
    permissions: frozenset[Permission]


class AuthorizationService:
    def __init__(self, uow: UnitOfWork, principal: Principal) -> None:
        self._uow = uow
        self._principal = principal

    @property
    def actor(self) -> User:
        return self._principal.user

    @property
    def is_system_admin(self) -> bool:
        return self._principal.session.is_system_admin

    def can_create_projects(self) -> bool:
        return self.is_system_admin or self._uow.project_creation_grants.allows(self.actor.id)

    def require_admin(self) -> None:
        if not self.is_system_admin:
            raise Forbidden('Действие доступно только системному администратору')

    @staticmethod
    def _roles(membership: Membership | None) -> frozenset[ProjectRole]:
        if membership is None:
            return frozenset()
        return membership.roles or frozenset({ProjectRole.TEAM_MEMBER})

    def permissions(self, project_id: int) -> frozenset[Permission]:
        if self.is_system_admin:
            if self._uow.projects.get(project_id) is None:
                raise NotFound('Project not found')
            return frozenset(Permission)
        membership = self._uow.memberships.get(project_id, self.actor.id)
        if membership is None:
            # A direct URL must not disclose a project outside the user's membership.
            raise NotFound('Project not found')
        return permissions_for_roles(self._roles(membership))

    def require(self, project_id: int, permission: Permission) -> None:
        if permission not in self.permissions(project_id):
            raise Forbidden('Недостаточно прав для действия в проекте')

    def creation_roles(self, project_id: int) -> list[str]:
        self.require(project_id, Permission.VIEW_PROJECT)
        member = self._uow.memberships.get(project_id, self.actor.id)
        roles = (
            {role.value for role in member.roles if role != ProjectRole.TEAM_MEMBER}
            if member
            else set()
        )
        if self.is_system_admin:
            roles.add('system_admin')
        return sorted(roles)

    def project_roles(self, project_id: int) -> frozenset[ProjectRole]:
        self.require(project_id, Permission.VIEW_PROJECT)
        return self._roles(self._uow.memberships.get(project_id, self.actor.id))

    def projects_with_access(self, projects: Sequence[Project]) -> list[ProjectAccess]:
        memberships = {
            item.project_id: item for item in self._uow.memberships.list_for_user(self.actor.id)
        }
        visible = []
        for project in projects:
            membership = memberships.get(project.id)
            if membership is None and not self.is_system_admin:
                continue
            roles = self._roles(membership)
            permissions = (
                frozenset(Permission) if self.is_system_admin else permissions_for_roles(roles)
            )
            visible.append(ProjectAccess(project, roles, permissions))
        return visible

    def permissions_for_projects(
        self, projects: Sequence[Project]
    ) -> dict[int, frozenset[Permission]]:
        if self.is_system_admin:
            return {project.id: frozenset(Permission) for project in projects}
        return {item.project.id: item.permissions for item in self.projects_with_access(projects)}
