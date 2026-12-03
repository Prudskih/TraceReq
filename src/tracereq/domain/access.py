"""Проектные роли отделены от внешней личности и системного администрирования."""

from dataclasses import dataclass
from enum import StrEnum

from tracereq.domain.identity import User


class ProjectRole(StrEnum):
    PRODUCT_OWNER = 'product_owner'
    ANALYST = 'analyst'
    LEAD_ANALYST = 'lead_analyst'
    TEAM_MEMBER = 'team_member'
    EXTERNAL_STAKEHOLDER = 'external_stakeholder'


class Permission(StrEnum):
    VIEW_PROJECT = 'view_project'
    COMMENT_REQUIREMENT = 'comment_requirement'
    MANAGE_CATALOGS = 'manage_catalogs'
    SUGGEST_REQUIREMENT = 'suggest_requirement'
    REVIEW_REQUIREMENT = 'review_requirement'
    START_APPROVAL = 'start_approval'
    DECIDE_APPROVAL = 'decide_approval'
    ESCALATE_REQUIREMENT = 'escalate_requirement'
    CLOSE_ESCALATION = 'close_escalation'
    EDIT_PROJECT = 'edit_project'
    DELETE_PROJECT = 'delete_project'
    MANAGE_MEMBERS = 'manage_members'
    ASSIGN_ROLES = 'assign_roles'
    CREATE_REQUIREMENT = 'create_requirement'
    EDIT_REQUIREMENT = 'edit_requirement'
    ARCHIVE_REQUIREMENT = 'archive_requirement'
    DELETE_REQUIREMENT = 'delete_requirement'
    MANAGE_LINKS = 'manage_links'
    EXPORT_MATRIX = 'export_matrix'
    ANALYZE_REQUIREMENT = 'analyze_requirement'


@dataclass(frozen=True, slots=True)
class Membership:
    project_id: int
    user_id: int
    roles: frozenset[ProjectRole]


@dataclass(frozen=True, slots=True)
class ProjectMember:
    user: User
    roles: frozenset[ProjectRole]


def permissions_for_roles(roles: frozenset[ProjectRole]) -> frozenset[Permission]:
    """Права назначенных ролей; членство без роли и мастер-доступ проверяются отдельно."""
    permissions: set[Permission] = set()
    if roles:
        permissions.update({Permission.VIEW_PROJECT, Permission.COMMENT_REQUIREMENT})
    if ProjectRole.PRODUCT_OWNER in roles:
        permissions.update(
            {
                Permission.CREATE_REQUIREMENT,
                Permission.MANAGE_MEMBERS,
                Permission.EDIT_PROJECT,
                Permission.DECIDE_APPROVAL,
                Permission.CLOSE_ESCALATION,
            }
        )
    if roles & {ProjectRole.ANALYST, ProjectRole.LEAD_ANALYST}:
        permissions.update(
            {
                Permission.CREATE_REQUIREMENT,
                Permission.EDIT_REQUIREMENT,
                Permission.ARCHIVE_REQUIREMENT,
                Permission.REVIEW_REQUIREMENT,
                Permission.START_APPROVAL,
                Permission.ESCALATE_REQUIREMENT,
                Permission.MANAGE_LINKS,
                Permission.EXPORT_MATRIX,
                Permission.ANALYZE_REQUIREMENT,
            }
        )
    if ProjectRole.LEAD_ANALYST in roles:
        permissions.add(Permission.MANAGE_CATALOGS)
    if ProjectRole.EXTERNAL_STAKEHOLDER in roles:
        permissions.add(Permission.SUGGEST_REQUIREMENT)
        permissions.add(Permission.DECIDE_APPROVAL)
        permissions.update({Permission.ESCALATE_REQUIREMENT, Permission.CLOSE_ESCALATION})
    return frozenset(permissions)
