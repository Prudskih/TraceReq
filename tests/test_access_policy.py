"""Согласованные права назначенных проектных ролей."""

import pytest

from tracereq.domain.access import Permission, ProjectRole, permissions_for_roles


@pytest.mark.parametrize('role', list(ProjectRole))
def test_assigned_project_roles_allow_viewing_the_whole_project(role):
    assert Permission.VIEW_PROJECT in permissions_for_roles(frozenset({role}))


@pytest.mark.parametrize('role', [ProjectRole.TEAM_MEMBER, ProjectRole.EXTERNAL_STAKEHOLDER])
def test_viewer_roles_cannot_modify_requirements_links_or_export(role):
    permissions = permissions_for_roles(frozenset({role}))
    assert not permissions & {
        Permission.EDIT_REQUIREMENT,
        Permission.MANAGE_LINKS,
        Permission.EXPORT_MATRIX,
        Permission.DELETE_REQUIREMENT,
        Permission.ASSIGN_ROLES,
    }


def test_lead_analyst_inherits_analyst_permissions():
    analyst = permissions_for_roles(frozenset({ProjectRole.ANALYST}))
    lead = permissions_for_roles(frozenset({ProjectRole.LEAD_ANALYST}))
    assert analyst <= lead
    assert {Permission.EDIT_REQUIREMENT, Permission.MANAGE_LINKS, Permission.EXPORT_MATRIX} <= lead


def test_product_owner_manages_members_but_cannot_assign_roles():
    permissions = permissions_for_roles(frozenset({ProjectRole.PRODUCT_OWNER}))
    assert Permission.MANAGE_MEMBERS in permissions
    assert Permission.CREATE_REQUIREMENT in permissions
    assert Permission.ASSIGN_ROLES not in permissions
    assert Permission.EDIT_REQUIREMENT not in permissions


def test_combined_roles_preserve_both_sets_of_permissions():
    roles = frozenset({ProjectRole.PRODUCT_OWNER, ProjectRole.ANALYST})
    permissions = permissions_for_roles(roles)
    assert {Permission.MANAGE_MEMBERS, Permission.EDIT_REQUIREMENT} <= permissions
    assert Permission.ASSIGN_ROLES not in permissions
