"""Согласованные инварианты окончательного согласования, без хранилища и HTTP."""

from dataclasses import replace
from datetime import datetime

import pytest
from pydantic import ValidationError

from tracereq.application.commands import RecordApprovalDecision
from tracereq.domain.access import Permission, ProjectRole, permissions_for_roles
from tracereq.domain.approvals import (
    ApprovalMode,
    ApprovalParticipant,
    ApprovalRound,
    has_required_approvals,
    have_same_approval_settings,
)


@pytest.mark.parametrize('mode', list(ApprovalMode))
def test_empty_assignment_cannot_approve(mode):
    assert not has_required_approvals(mode, frozenset(), frozenset({1}))


def test_all_mode_requires_each_assigned_approver():
    assigned = frozenset({1, 2})
    assert not has_required_approvals(ApprovalMode.ALL, assigned, frozenset({1, 3}))
    assert has_required_approvals(ApprovalMode.ALL, assigned, frozenset({1, 2}))


def test_one_mode_needs_one_assigned_approval_regardless_of_other_responses():
    assigned = frozenset({1, 2, 3})
    assert has_required_approvals(ApprovalMode.ONE, assigned, frozenset({2}))
    assert not has_required_approvals(ApprovalMode.ONE, assigned, frozenset({4}))


@pytest.mark.parametrize('action', ['return', 'reject'])
@pytest.mark.parametrize('comment', ['', ' \n\t'])
def test_negative_decision_requires_explanation(action, comment):
    with pytest.raises(ValidationError):
        RecordApprovalDecision(action=action, comment=comment)


def test_approval_does_not_require_comment_and_actor_cannot_be_supplied():
    assert RecordApprovalDecision(action='approve').comment == ''
    with pytest.raises(ValidationError):
        RecordApprovalDecision.model_validate({'action': 'approve', 'user_id': 42})


@pytest.mark.parametrize('role', list(ProjectRole))
def test_approval_permissions_respect_role_responsibilities(role):
    permissions = permissions_for_roles(frozenset({role}))
    analyst = role in {ProjectRole.ANALYST, ProjectRole.LEAD_ANALYST}
    approver = role in {ProjectRole.PRODUCT_OWNER, ProjectRole.EXTERNAL_STAKEHOLDER}
    assert (Permission.REVIEW_REQUIREMENT in permissions) == analyst
    assert (Permission.START_APPROVAL in permissions) == analyst
    # The service will additionally require assignment to the concrete round.
    assert (Permission.DECIDE_APPROVAL in permissions) == approver


def test_batch_requires_identical_mode_and_assigned_identities():
    first = ApprovalRound(
        1,
        1,
        1,
        1,
        ApprovalMode.ALL,
        (ApprovalParticipant(1, 'First'), ApprovalParticipant(2, 'Second')),
        'open',
        1,
        3,
        'Analyst',
        datetime(2026, 11, 22),
        None,
    )
    second = replace(
        first,
        id=2,
        requirement_id=2,
        approvers=(ApprovalParticipant(2, 'Renamed'), ApprovalParticipant(1, 'First')),
    )
    assert have_same_approval_settings([first, second])
    assert not have_same_approval_settings([first, replace(second, mode=ApprovalMode.ONE)])
    assert not have_same_approval_settings(
        [first, replace(second, approvers=(ApprovalParticipant(3, 'Other'),))]
    )
    assert not have_same_approval_settings([])
