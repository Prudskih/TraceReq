"""Право прямого подтверждения зависит от автора изменения, а не владельца ветки."""

import pytest

from tracereq.domain.changes import permits_direct_confirmation


def test_stakeholder_editing_own_requirement_can_receive_direct_confirmation():
    assert permits_direct_confirmation(
        requirement_creator_role='external_stakeholder',
        requirement_author_user_id=10,
        revision_editor_user_id=10,
        revision_editor_role='external_stakeholder',
    )


@pytest.mark.parametrize('role', ['analyst', 'lead_analyst', 'system_admin', 'legacy'])
def test_analytical_or_unknown_edit_cannot_bypass_reapproval(role):
    assert not permits_direct_confirmation(
        requirement_creator_role='external_stakeholder',
        requirement_author_user_id=10,
        revision_editor_user_id=10,
        revision_editor_role=role,
    )


@pytest.mark.parametrize(
    'creator_role,author_id,editor_id',
    [
        ('external_stakeholder', 10, 20),
        ('analyst', 10, 10),
        ('product_owner', 10, 10),
        ('legacy', 10, 10),
        ('external_stakeholder', None, None),
    ],
)
def test_source_membership_or_unknown_authorship_is_not_ownership(
    creator_role, author_id, editor_id
):
    assert not permits_direct_confirmation(
        requirement_creator_role=creator_role,
        requirement_author_user_id=author_id,
        revision_editor_user_id=editor_id,
        revision_editor_role='external_stakeholder',
    )
