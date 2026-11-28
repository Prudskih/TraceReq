"""Управление составом проекта отделено от назначения ролей."""

from __future__ import annotations

from tracereq.application.authorization import AuthorizationService
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission, ProjectMember, ProjectRole
from tracereq.domain.errors import NotFound
from tracereq.domain.identity import User


class MembershipService:
    def __init__(self, uow: UnitOfWork, access: AuthorizationService) -> None:
        self._uow = uow
        self._access = access

    def list_members(self, project_id: int) -> list[ProjectMember]:
        self._access.require(project_id, Permission.MANAGE_MEMBERS)
        return self._uow.memberships.list_members(project_id)

    def candidates(self, project_id: int) -> list[User]:
        self._access.require(project_id, Permission.MANAGE_MEMBERS)
        return self._uow.users.list()

    def add(
        self, project_id: int, user_id: int, roles: frozenset[ProjectRole] | None = None
    ) -> None:
        self._access.require(project_id, Permission.MANAGE_MEMBERS)
        if roles is not None:
            self._access.require(project_id, Permission.ASSIGN_ROLES)
        if self._uow.users.get(user_id) is None:
            raise NotFound('User not found')
        if self._uow.memberships.get(project_id, user_id) is None:
            self._uow.memberships.add(project_id, user_id)
            if roles is not None:
                self._uow.memberships.set_roles(project_id, user_id, roles)
        self._uow.commit()

    def remove(self, project_id: int, user_id: int) -> None:
        self._access.require(project_id, Permission.MANAGE_MEMBERS)
        if self._uow.memberships.get(project_id, user_id) is None:
            raise NotFound('Project member not found')
        self._uow.memberships.remove(project_id, user_id)
        self._uow.commit()

    def set_roles(self, project_id: int, user_id: int, roles: frozenset[ProjectRole]) -> None:
        self._access.require(project_id, Permission.ASSIGN_ROLES)
        if self._uow.memberships.get(project_id, user_id) is None:
            raise NotFound('Project member not found')
        self._uow.memberships.set_roles(project_id, user_id, roles)
        self._uow.commit()

    def users(self) -> list[User]:
        self._access.require_admin()
        return self._uow.users.list()

    def creation_grants(self) -> set[int]:
        self._access.require_admin()
        return self._uow.project_creation_grants.list_user_ids()

    def set_creation_grant(self, user_id: int, allowed: bool) -> None:
        self._access.require_admin()
        if self._uow.users.get(user_id) is None:
            raise NotFound('User not found')
        self._uow.project_creation_grants.set_allowed(user_id, allowed)
        self._uow.commit()
