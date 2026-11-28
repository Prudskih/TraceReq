"""Проверки хранения согласований без ещё не согласованных переходов процесса."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tracereq.domain.approvals import ApprovalAction, ApprovalMode
from tracereq.domain.errors import Conflict
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.models import ApprovalDecisionRow, ApprovalRoundRow
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.web.app import create_app


@pytest.fixture
def storage(migrated_settings, login_client):
    upgrade_database(migrated_settings)
    app = create_app(migrated_settings)
    with TestClient(app) as client:
        principal = login_client(app, client)
        project = client.post('/api/projects', json={'name': 'Approval storage'}).json()
        base = f'/api/projects/{project["id"]}'
        requirement = client.post(
            base + '/requirements',
            json={
                'title': 'Immutable content',
                'requirement_type': 'Бизнес-требование',
            },
        ).json()
        proposal = client.get(base + f'/requirements/{requirement["id"]}/proposals').json()[0]
        with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
            approver = uow.users.save('https://identity.test', 'approver', 'Original name')
            uow.commit()
        yield app, client, base, requirement, proposal, principal.user, approver


def test_configuration_optimistic_update_does_not_replace_newer_settings(storage):
    app, client, base, requirement, proposal, actor, approver = storage
    factory = app.state.session_factory
    with SqlAlchemyUnitOfWork(factory) as uow:
        empty = uow.approvals.configuration(proposal['id'])
        assert empty.mode is None and not empty.approver_ids and empty.version == 0
        saved = uow.approvals.save_configuration(
            proposal['id'], empty.version, ApprovalMode.ALL, frozenset({approver.id})
        )
        uow.commit()
    with SqlAlchemyUnitOfWork(factory) as uow:
        uow.approvals.save_configuration(
            proposal['id'], saved.version, ApprovalMode.ONE, saved.approver_ids
        )
        uow.commit()
    with pytest.raises(Conflict):
        with SqlAlchemyUnitOfWork(factory) as uow:
            uow.approvals.save_configuration(
                proposal['id'], saved.version, ApprovalMode.ALL, frozenset()
            )
            uow.commit()
    with SqlAlchemyUnitOfWork(factory) as uow:
        current = uow.approvals.configuration(proposal['id'])
        assert current.version == 2
        assert current.mode == ApprovalMode.ONE
        assert current.approver_ids == frozenset({approver.id})


def test_round_and_decision_preserve_participant_names_and_revision(storage):
    app, client, base, requirement, proposal, actor, approver = storage
    factory = app.state.session_factory
    with SqlAlchemyUnitOfWork(factory) as uow:
        round_ = uow.approvals.start_round(
            requirement['id'],
            proposal['id'],
            proposal['head_revision_id'],
            ApprovalMode.ONE,
            [approver],
            actor,
        )
        decision = uow.approvals.add_decision(
            round_.id, approver, ApprovalAction.RETURN, 'Needs detail'
        )
        uow.users.save(approver.issuer, approver.subject, 'New name')
        uow.commit()
    with SqlAlchemyUnitOfWork(factory) as uow:
        loaded = uow.approvals.get_round(requirement['id'], round_.id)
        assert loaded.approvers[0].username == 'Original name'
        assert loaded.revision_id == proposal['head_revision_id']
        assert loaded.started_by_user_id == actor.id
        assert uow.approvals.get_round(requirement['id'] + 1, round_.id) is None
        assert uow.approvals.decisions(round_.id)[0] == decision
        assert decision.username == 'Original name'
        assert decision.created_at is not None


def test_conflict_rolls_back_decision_and_round_state_together(storage):
    app, client, base, requirement, proposal, actor, approver = storage
    factory = app.state.session_factory
    with SqlAlchemyUnitOfWork(factory) as uow:
        round_ = uow.approvals.start_round(
            requirement['id'],
            proposal['id'],
            proposal['head_revision_id'],
            ApprovalMode.ALL,
            [approver],
            actor,
        )
        uow.commit()
    with SqlAlchemyUnitOfWork(factory) as uow:
        uow.approvals.advance_round(round_.id, round_.version, 'open')
        uow.commit()
    with pytest.raises(Conflict):
        with SqlAlchemyUnitOfWork(factory) as uow:
            uow.approvals.add_decision(round_.id, approver, ApprovalAction.APPROVE, '')
            uow.approvals.advance_round(round_.id, round_.version, 'approved')
            uow.commit()
    with SqlAlchemyUnitOfWork(factory) as uow:
        assert uow.approvals.decisions(round_.id) == []
        loaded = uow.approvals.get_round(requirement['id'], round_.id)
        assert loaded.version == 2
        assert loaded.state == 'open'
        assert loaded.finished_at is None


def test_cascades_remove_approval_data_with_requirement(storage):
    app, client, base, requirement, proposal, actor, approver = storage
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        uow.approvals.save_configuration(
            proposal['id'], 0, ApprovalMode.ONE, frozenset({approver.id})
        )
        round_ = uow.approvals.start_round(
            requirement['id'],
            proposal['id'],
            proposal['head_revision_id'],
            ApprovalMode.ONE,
            [approver],
            actor,
        )
        uow.approvals.add_decision(round_.id, approver, ApprovalAction.REJECT, 'Not relevant')
        uow.commit()
    assert client.delete(base + f'/requirements/{requirement["id"]}').status_code == 200
    with app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(ApprovalRoundRow)) == 0
        assert session.scalar(select(func.count()).select_from(ApprovalDecisionRow)) == 0


def test_read_api_scopes_rounds_settings_and_decisions_to_requirement_and_project(
    storage, login_client
):
    app, client, base, requirement, proposal, actor, approver = storage
    url = base + f'/requirements/{requirement["id"]}'
    settings_url = url + f'/proposals/{proposal["id"]}/approval-settings'
    assert client.get(settings_url).json() == {
        'proposal_id': proposal['id'],
        'mode': None,
        'approver_ids': [],
        'version': 0,
    }
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        round_ = uow.approvals.start_round(
            requirement['id'],
            proposal['id'],
            proposal['head_revision_id'],
            ApprovalMode.ALL,
            [approver],
            actor,
        )
        uow.approvals.add_decision(round_.id, approver, ApprovalAction.RETURN, 'Explain source')
        uow.commit()
    round_url = url + f'/approval-rounds/{round_.id}'
    details = client.get(round_url).json()
    assert details['round']['revision_id'] == proposal['head_revision_id']
    assert details['decisions'][0]['comment'] == 'Explain source'
    assert len(client.get(url + '/approval-rounds?limit=1').json()) == 1
    assert client.get(url + f'/approval-rounds?before_id={round_.id}').json() == []
    assert client.get(url + '/approval-rounds?limit=101').status_code == 422
    assert client.get(url + f'/proposals/{proposal["id"] + 1}/approval-settings').status_code == 404
    other = client.post('/api/projects', json={'name': 'Other approvals'}).json()['id']
    assert client.get(round_url.replace(base, f'/api/projects/{other}')).status_code == 404
    login_client(app, client, 'outsider', is_system_admin=False)
    for path in (settings_url, url + '/approval-rounds', round_url):
        assert client.get(path).status_code == 404
