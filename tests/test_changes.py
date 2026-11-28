"""Сценарии изменения действующей редакции и эскалаций через HTTP."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tracereq.infrastructure.persistence.history import SqlAlchemyHistoryRepository
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.web.app import create_app


@pytest.fixture
def flow(migrated_settings, login_client):
    upgrade_database(migrated_settings)
    app = create_app(migrated_settings)
    with TestClient(app) as client:

        def login(name='admin'):
            return login_client(app, client, name, is_system_admin=name == 'admin')

        login()
        project = client.post('/api/projects', json={'name': 'Changes'}).json()
        base = f'/api/projects/{project["id"]}'
        users = {}
        for name, roles in {
            'analyst': ['analyst'],
            'alice': ['external_stakeholder'],
            'bob': ['external_stakeholder'],
            'owner': ['product_owner'],
            'owner2': ['product_owner'],
            'team': [],
        }.items():
            users[name] = login(name).user
            login()
            assert (
                client.post(base + '/members', json={'user_id': users[name].id}).status_code == 201
            )
            assert (
                client.put(
                    base + f'/members/{users[name].id}/roles', json={'roles': roles}
                ).status_code
                == 200
            )

        def initial(author='alice'):
            login(author)
            req = client.post(
                base + '/requirements',
                json={
                    'title': 'V1',
                    'requirement_type': 'Бизнес-требование',
                    'source_user_ids': [users['owner'].id],
                },
            ).json()
            url = base + f'/requirements/{req["id"]}'
            proposal = client.get(url + '/proposals').json()[0]
            names = ('owner',) if author == 'owner' else ('alice',)
            config = client.put(
                url + f'/proposals/{proposal["id"]}/approval-settings',
                json={
                    'expected_version': 0,
                    'mode': 'one',
                    'approver_ids': [users[name].id for name in names],
                },
            ).json()
            login('analyst')
            if author != 'analyst':
                assert (
                    client.post(
                        url + f'/proposals/{proposal["id"]}/reviews',
                        json={
                            'expected_revision_id': proposal['head_revision_id'],
                            'action': 'accept',
                        },
                    ).status_code
                    == 201
                )
            run = client.post(
                url + f'/proposals/{proposal["id"]}/approval-rounds',
                json={
                    'expected_revision_id': proposal['head_revision_id'],
                    'expected_configuration_version': config['version'],
                },
            )
            assert run.status_code == 201, run.text
            login(names[0])
            assert (
                client.post(
                    url + f'/approval-rounds/{run.json()["id"]}/decisions',
                    json={'action': 'approve'},
                ).status_code
                == 201
            )
            return url, client.get(url).json(), proposal

        def edit(url, actor='alice', title='V2', **extra):
            login(actor)
            proposal = client.get(url + '/proposals').json()[0]
            response = client.put(
                url + f'/proposals/{proposal["id"]}',
                json={'expected_revision_id': proposal['head_revision_id'], 'title': title} | extra,
            )
            assert response.status_code == 200, response.text
            return response.json()

        def new_branch(url, actor='alice'):
            login(actor)
            current = client.get(url).json()['active_revision_id']
            response = client.post(url + '/proposals', json={'base_revision_id': current})
            assert response.status_code == 201, response.text
            return response.json()

        yield SimpleNamespace(
            app=app,
            client=client,
            base=base,
            login=login,
            users=users,
            initial=initial,
            edit=edit,
            new_branch=new_branch,
        )


def test_direct_confirmation_publishes_and_auto_closes_escalation(flow):
    f = flow
    url, old, proposal = f.initial()
    revision = f.edit(url)
    assert revision['editor_role'] == 'external_stakeholder'
    assert revision['base_active_revision_id'] == old['active_revision_id']
    assert f.client.get(url).json()['title'] == 'V1'
    escalation = f.client.post(url + '/escalations', json={'reason': 'Discuss wording'}).json()
    assert f.client.get(url).json()['has_open_escalation'] is True
    f.login('analyst')
    result = f.client.post(
        url + f'/proposals/{proposal["id"]}/confirm-change',
        json={'expected_revision_id': revision['id']},
    )
    assert result.status_code == 201, result.text
    current = f.client.get(url).json()
    assert current['title'] == 'V2' and current['active_revision_id'] == revision['id']
    assert current['has_open_escalation'] is False
    closed = f.client.get(url + '/escalations').json()[0]
    assert closed['id'] == escalation['id'] and closed['resolution'] == 'published'
    assert closed['published_revision_id'] == revision['id']


@pytest.mark.parametrize('author', ['alice', 'owner', 'analyst'])
def test_analyst_change_requires_new_round_and_preserves_active_content(flow, author):
    f = flow
    url, old, proposal = f.initial(author)
    revision = f.edit(url, 'analyst')
    assert (
        f.client.post(
            url + f'/proposals/{proposal["id"]}/confirm-change',
            json={'expected_revision_id': revision['id']},
        ).status_code
        == 409
    )
    assert f.client.get(url).json()['active_revision_id'] == old['active_revision_id']
    config = f.client.get(url + f'/proposals/{proposal["id"]}/approval-settings').json()
    run = f.client.post(
        url + f'/proposals/{proposal["id"]}/approval-rounds',
        json={
            'expected_revision_id': revision['id'],
            'expected_configuration_version': config['version'],
        },
    )
    assert run.status_code == 201, run.text
    assert f.client.get(url).json()['title'] == 'V1'
    f.login('owner' if author == 'owner' else 'alice')
    assert (
        f.client.post(
            url + f'/approval-rounds/{run.json()["id"]}/decisions', json={'action': 'approve'}
        ).status_code
        == 201
    )
    assert f.client.get(url).json()['active_revision_id'] == revision['id']


@pytest.mark.parametrize('manual_close', [True, False])
def test_escalated_change_reapproval_survives_manual_marker_close(flow, manual_close):
    f = flow
    url, old, proposal = f.initial()
    revision = f.edit(url)
    f.login('analyst')
    path = url + f'/proposals/{proposal["id"]}'
    escalation = f.client.post(
        path + '/escalate-change',
        json={'expected_revision_id': revision['id'], 'reason': 'Integration risk'},
    )
    assert escalation.status_code == 201, escalation.text
    assert (
        f.client.post(
            path + '/confirm-change', json={'expected_revision_id': revision['id']}
        ).status_code
        == 409
    )
    config = f.client.get(path + '/approval-settings').json()
    run = f.client.post(
        path + '/approval-rounds',
        json={
            'expected_revision_id': revision['id'],
            'expected_configuration_version': config['version'],
        },
    ).json()
    if manual_close:
        f.login('owner')  # A source with the product owner role can close the marker.
        assert (
            f.client.post(
                url + f'/escalations/{escalation.json()["id"]}/close',
                json={'reason': 'Discussed; continue voting'},
            ).status_code
            == 200
        )
    assert f.client.get(url).json()['active_revision_id'] == old['active_revision_id']
    assert f.client.get(url + f'/approval-rounds/{run["id"]}').json()['round']['state'] == 'open'
    f.login('alice')
    assert (
        f.client.post(
            url + f'/approval-rounds/{run["id"]}/decisions', json={'action': 'approve'}
        ).status_code
        == 201
    )
    assert f.client.get(url).json()['active_revision_id'] == revision['id']
    closed = f.client.get(url + '/escalations').json()[0]
    assert closed['state'] == 'closed'
    assert closed['resolution'] == ('unchanged' if manual_close else 'published')


def test_only_author_source_or_initiator_with_proper_role_can_close(flow):
    f = flow
    url, old, proposal = f.initial()
    f.login('bob')  # Any stakeholder may initiate, without being a source.
    opened = f.client.post(url + '/escalations', json={'reason': 'Concern'})
    assert opened.status_code == 201
    escalation_id = opened.json()['id']
    assert f.client.post(url + '/escalations', json={'reason': 'Duplicate'}).status_code == 409
    f.login('owner2')
    assert (
        f.client.post(
            url + f'/escalations/{escalation_id}/close', json={'reason': 'Not involved'}
        ).status_code
        == 403
    )
    f.login('analyst')
    assert (
        f.client.post(
            url + f'/escalations/{escalation_id}/close', json={'reason': 'Analyst only'}
        ).status_code
        == 403
    )
    f.login('bob')
    assert (
        f.client.post(url + f'/escalations/{escalation_id}/close', json={'reason': ' '}).status_code
        == 422
    )
    assert (
        f.client.post(
            url + f'/escalations/{escalation_id}/close', json={'reason': 'No change needed'}
        ).status_code
        == 200
    )
    assert f.client.get(url).json()['active_revision_id'] == old['active_revision_id']


def test_stale_proposal_cannot_publish_edit_or_start_round(flow):
    f = flow
    url, old, proposal = f.initial()
    stale = f.new_branch(url)
    changed = f.edit(url)
    f.login('analyst')
    assert (
        f.client.post(
            url + f'/proposals/{proposal["id"]}/confirm-change',
            json={'expected_revision_id': changed['id']},
        ).status_code
        == 201
    )
    assert (
        f.client.post(
            url + f'/proposals/{stale["id"]}/confirm-change',
            json={'expected_revision_id': stale['head_revision_id']},
        ).status_code
        == 409
    )
    assert (
        f.client.put(
            url + f'/proposals/{stale["id"]}',
            json={'expected_revision_id': stale['head_revision_id'], 'title': 'Stale'},
        ).status_code
        == 409
    )
    assert (
        f.client.post(
            url + '/proposals', json={'base_revision_id': old['active_revision_id']}
        ).status_code
        == 409
    )
    fresh = f.new_branch(url, 'analyst')
    assert (
        f.client.get(url + f'/revisions/{fresh["head_revision_id"]}').json()[
            'base_active_revision_id'
        ]
        == changed['id']
    )


def test_combined_roles_are_selected_and_saved_per_revision(flow):
    f = flow
    url, old, proposal = f.initial()
    f.login()
    assert (
        f.client.put(
            f.base + f'/members/{f.users["alice"].id}/roles',
            json={'roles': ['analyst', 'external_stakeholder']},
        ).status_code
        == 200
    )
    f.login('alice')
    body = {'expected_revision_id': proposal['head_revision_id'], 'title': 'Choice'}
    assert f.client.put(url + f'/proposals/{proposal["id"]}', json=body).status_code == 400
    assert (
        f.client.put(
            url + f'/proposals/{proposal["id"]}', json=body | {'editor_role': 'product_owner'}
        ).status_code
        == 403
    )
    revision = f.client.put(
        url + f'/proposals/{proposal["id"]}', json=body | {'editor_role': 'analyst'}
    ).json()
    assert revision['editor_role'] == 'analyst'
    f.login('analyst')
    assert (
        f.client.post(
            url + f'/proposals/{proposal["id"]}/confirm-change',
            json={'expected_revision_id': revision['id']},
        ).status_code
        == 409
    )


def test_publication_failure_rolls_back_revision_pointer_and_escalation(flow, monkeypatch):
    f = flow
    url, old, proposal = f.initial()
    revision = f.edit(url)
    escalation = f.client.post(url + '/escalations', json={'reason': 'Track'}).json()
    f.login('analyst')
    original = SqlAlchemyHistoryRepository.add

    def fail_close(self, requirement_id, change_type, *args, **kwargs):
        if change_type == 'ESCALATION_CLOSE':
            raise RuntimeError('close audit failed')
        return original(self, requirement_id, change_type, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyHistoryRepository, 'add', fail_close)
        with pytest.raises(RuntimeError, match='close audit failed'):
            f.client.post(
                url + f'/proposals/{proposal["id"]}/confirm-change',
                json={'expected_revision_id': revision['id']},
            )
    assert f.client.get(url).json()['active_revision_id'] == old['active_revision_id']
    assert f.client.get(url + '/escalations').json()[0]['id'] == escalation['id']
    assert f.client.get(url + '/escalations').json()[0]['state'] == 'open'


def test_concurrent_confirmations_do_not_overwrite_newer_active_revision(flow, login_client):
    f = flow
    url, old, proposal = f.initial()
    first = f.edit(url)
    other = f.new_branch(url)
    with TestClient(f.app) as c1, TestClient(f.app) as c2:
        for client in (c1, c2):
            login_client(f.app, client, 'analyst', is_system_admin=False)
        barrier = Barrier(2)

        def confirm(pair):
            client, proposal_id, revision_id = pair
            barrier.wait(timeout=10)
            return client.post(
                url + f'/proposals/{proposal_id}/confirm-change',
                json={'expected_revision_id': revision_id},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(
                    confirm,
                    [
                        (c1, proposal['id'], first['id']),
                        (c2, other['id'], other['head_revision_id']),
                    ],
                )
            )
        assert sorted(result.status_code for result in results) == [201, 409]


def test_escalation_scope_and_member_permissions(flow):
    f = flow
    url, old, proposal = f.initial()
    f.login('team')
    assert f.client.get(url + '/escalations').status_code == 200
    assert f.client.post(url + '/escalations', json={'reason': 'No'}).status_code == 403
    f.login('stranger')
    assert f.client.get(url + '/escalations/status').status_code == 404
    assert f.client.post(url + '/escalations', json={'reason': 'No'}).status_code == 404


@pytest.mark.parametrize('action', ['return', 'reject'])
def test_negative_reapproval_retains_active_revision_and_escalation(flow, action):
    f = flow
    url, old, proposal = f.initial()
    revision = f.edit(url, 'analyst')
    assert f.client.post(url + '/escalations', json={'reason': 'Change risk'}).status_code == 201
    config = f.client.get(url + f'/proposals/{proposal["id"]}/approval-settings').json()
    run = f.client.post(
        url + f'/proposals/{proposal["id"]}/approval-rounds',
        json={
            'expected_revision_id': revision['id'],
            'expected_configuration_version': config['version'],
        },
    ).json()
    f.login('alice')
    response = f.client.post(
        url + f'/approval-rounds/{run["id"]}/decisions',
        json={'action': action, 'comment': 'Needs work'},
    )
    assert response.status_code == 201
    current = f.client.get(url).json()
    assert current['active_revision_id'] == old['active_revision_id'] and current['title'] == 'V1'
    assert current['has_open_escalation'] is True


def test_deletion_cascades_change_and_escalation_history(flow):
    f = flow
    url, old, proposal = f.initial()
    f.edit(url)
    assert f.client.post(url + '/escalations', json={'reason': 'Cleanup'}).status_code == 201
    f.login()
    assert f.client.delete(url).status_code == 200
    assert f.client.get(url + '/escalations').status_code == 404
    assert f.client.delete(f.base).status_code == 200
