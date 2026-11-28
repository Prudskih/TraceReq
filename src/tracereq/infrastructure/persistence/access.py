"""Хранение членства и проектных ролей; репозитории не фиксируют транзакцию."""

from sqlalchemy import and_, delete, select
from sqlalchemy.orm import Session

from tracereq.domain.access import Membership, ProjectMember, ProjectRole
from tracereq.infrastructure.persistence.identity import user_entity
from tracereq.infrastructure.persistence.models import (
    MembershipRoleRow,
    MembershipRow,
    ProjectCreationGrantRow,
    UserRow,
)


class SqlAlchemyMembershipRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, project_id: int, user_id: int) -> Membership | None:
        row = self._session.get(MembershipRow, (project_id, user_id))
        if row is None:
            return None
        roles = self._session.scalars(
            select(MembershipRoleRow.role).where(
                MembershipRoleRow.project_id == project_id, MembershipRoleRow.user_id == user_id
            )
        )
        return Membership(project_id, user_id, frozenset(roles))

    def list_for_user(self, user_id: int) -> list[Membership]:
        rows = self._session.execute(
            select(MembershipRow.project_id, MembershipRoleRow.role)
            .outerjoin(
                MembershipRoleRow,
                and_(
                    MembershipRoleRow.project_id == MembershipRow.project_id,
                    MembershipRoleRow.user_id == MembershipRow.user_id,
                ),
            )
            .where(MembershipRow.user_id == user_id)
        )
        roles: dict[int, set[ProjectRole]] = {}
        for project_id, role in rows:
            roles.setdefault(project_id, set())
            if role is not None:
                roles[project_id].add(role)
        return [
            Membership(project_id, user_id, frozenset(values))
            for project_id, values in roles.items()
        ]

    def list_members(self, project_id: int) -> list[ProjectMember]:
        rows = self._session.execute(
            select(UserRow, MembershipRoleRow.role)
            .join(MembershipRow, MembershipRow.user_id == UserRow.id)
            .outerjoin(
                MembershipRoleRow,
                and_(
                    MembershipRoleRow.project_id == MembershipRow.project_id,
                    MembershipRoleRow.user_id == MembershipRow.user_id,
                ),
            )
            .where(MembershipRow.project_id == project_id)
            .order_by(UserRow.username, UserRow.id)
        )
        members: dict[int, ProjectMember] = {}
        for user, role in rows:
            existing = members.get(user.id)
            roles = existing.roles if existing else frozenset()
            if role is not None:
                roles = roles | {role}
            members[user.id] = ProjectMember(user_entity(user), roles)
        return list(members.values())

    def add(self, project_id: int, user_id: int) -> None:
        self._session.add(MembershipRow(project_id=project_id, user_id=user_id))
        self._session.flush()

    def remove(self, project_id: int, user_id: int) -> None:
        self._session.execute(
            delete(MembershipRow).where(
                MembershipRow.project_id == project_id, MembershipRow.user_id == user_id
            )
        )

    def set_roles(self, project_id: int, user_id: int, roles: frozenset[ProjectRole]) -> None:
        self._session.execute(
            delete(MembershipRoleRow).where(
                MembershipRoleRow.project_id == project_id, MembershipRoleRow.user_id == user_id
            )
        )
        self._session.add_all(
            [MembershipRoleRow(project_id=project_id, user_id=user_id, role=role) for role in roles]
        )
        self._session.flush()


class SqlAlchemyProjectCreationGrantRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def allows(self, user_id: int) -> bool:
        return self._session.get(ProjectCreationGrantRow, user_id) is not None

    def list_user_ids(self) -> set[int]:
        return set(self._session.scalars(select(ProjectCreationGrantRow.user_id)))

    def set_allowed(self, user_id: int, allowed: bool) -> None:
        self._session.execute(
            delete(ProjectCreationGrantRow).where(ProjectCreationGrantRow.user_id == user_id)
        )
        if allowed:
            self._session.add(ProjectCreationGrantRow(user_id=user_id))
