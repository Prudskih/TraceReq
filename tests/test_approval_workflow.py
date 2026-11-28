"""Полные сценарии этапа 5 через HTTP на обеих СУБД."""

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
        project = client.post('/api/projects', json={'name': 'Approval workflow'}).json()
        base = f'/api/projects/{project["id"]}'
        users = {}
        for name, roles in {
            'analyst': ['analyst'],
            'analyst2': ['lead_analyst'],
            'owner': ['product_owner'],
            'owner2': ['product_owner'],
            'alice': ['external_stakeholder'],
            'bob': ['external_stakeholder'],
            'carol': ['external_stakeholder'],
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

        def create(name='analyst', sources=()):
            login(name)
            response = client.post(
                base + '/requirements',
                json={
                    'title': 'Approve me',
                    'requirement_type': 'Бизнес-требование',
                    'source_user_ids': [users[item].id for item in sources],
                },
            )
            assert response.status_code == 201, response.text
            req = response.json()
            url = base + f'/requirements/{req["id"]}'
            proposal = client.get(url + '/proposals').json()[0]
            return req, url, proposal

        def configure(url, proposal, mode='all', names=('alice', 'bob')):
            response = client.put(
                url + f'/proposals/{proposal["id"]}/approval-settings',
                json={
                    'expected_version': 0,
                    'mode': mode,
                    'approver_ids': [users[name].id for name in names],
                },
            )
            assert response.status_code == 200, response.text
            return response.json()

        def start(url, proposal, config):
            login('analyst')
            response = client.post(
                url + f'/proposals/{proposal["id"]}/approval-rounds',
                json={
                    'expected_revision_id': proposal['head_revision_id'],
                    'expected_configuration_version': config['version'],
                },
            )
            assert response.status_code == 201, response.text
            return response.json()

        def vote(url, round_, name, action, comment=''):
            login(name)
            return client.post(
                url + f'/approval-rounds/{round_["id"]}/decisions',
                json={'action': action, 'comment': comment},
            )

        yield SimpleNamespace(
            app=app,
            client=client,
            base=base,
            users=users,
            login=login,
            create=create,
            configure=configure,
            start=start,
            vote=vote,
        )


def test_batch_preview_uses_exact_branch_and_is_read_only(flow):
    f = flow
    req, url, proposal = f.create()
    alternative = f.client.post(
        url + '/proposals', json={'base_revision_id': proposal['head_revision_id']}
    ).json()
    changed = f.client.put(
        url + f'/proposals/{alternative["id"]}',
        json={
            'title': 'Согласуемая альтернатива',
            'expected_revision_id': alternative['head_revision_id'],
        },
    ).json()
    alternative['head_revision_id'] = changed['id']
    first = f.start(url, alternative, f.configure(url, alternative))
    req2, url2, proposal2 = f.create()
    second = f.start(url2, proposal2, f.configure(url2, proposal2))
    f.login('alice')
    before = [f.client.get(path + '/history').json() for path in (url, url2)]
    preview = f.client.post(
        f.base + '/approval-decisions/preview', json={'requirement_ids': [req['id'], req2['id']]}
    )
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data['compatible'] is True and data['mode'] == 'all'
    assert [item['title'] for item in data['items']] == ['Согласуемая альтернатива', 'Approve me']
    assert [item['round']['id'] for item in data['items']] == [first['id'], second['id']]
    assert data['items'][0]['revision_number'] == changed['number']
    assert {person['user_id'] for person in data['approvers']} == {
        f.users['alice'].id,
        f.users['bob'].id,
    }
    assert [f.client.get(path + '/history').json() for path in (url, url2)] == before
    assert f.client.get(url).json()['title'] == 'Approve me'


def test_batch_preview_explains_different_settings_and_unavailable_decisions(flow):
    f = flow
    req, url, proposal = f.create()
    first = f.start(url, proposal, f.configure(url, proposal))
    req2, url2, proposal2 = f.create()
    f.start(url2, proposal2, f.configure(url2, proposal2, 'one', ('alice', 'carol')))
    req3, _, _ = f.create()
    f.vote(url, first, 'alice', 'approve')
    data = f.client.post(
        f.base + '/approval-decisions/preview',
        json={'requirement_ids': [req['id'], req2['id'], req3['id']]},
    ).json()
    assert data['compatible'] is False
    assert 'уже принято' in data['items'][0]['problem']
    assert 'режим согласования' in data['items'][1]['problem']
    assert 'состав согласующих' in data['items'][1]['problem']
    assert data['items'][2]['problem'] == 'Нет открытого раунда согласования'
    assert data['mode'] is None and data['approvers'] == []
    f.login('team')
    assert (
        f.client.post(
            f.base + '/approval-decisions/preview', json={'requirement_ids': [req['id']]}
        ).status_code
        == 403
    )
    assert f.client.get(f'/project/{req["project_id"]}/approval-decisions').status_code == 403


def test_batch_preview_does_not_bypass_atomic_revalidation_or_project_boundary(flow):
    f = flow
    req, url, proposal = f.create()
    first = f.start(url, proposal, f.configure(url, proposal))
    req2, url2, proposal2 = f.create()
    second = f.start(url2, proposal2, f.configure(url2, proposal2))
    f.login('alice')
    assert f.client.post(
        f.base + '/approval-decisions/preview', json={'requirement_ids': [req['id'], req2['id']]}
    ).json()['compatible']
    f.vote(url2, second, 'bob', 'reject', 'Раунд завершён после просмотра')
    f.login('alice')
    result = f.client.post(
        f.base + '/approval-decisions',
        json={'round_ids': [first['id'], second['id']], 'action': 'approve'},
    )
    assert result.status_code == 409
    assert f.client.get(url + f'/approval-rounds/{first["id"]}').json()['decisions'] == []
    f.login('admin')
    other = f.client.post('/api/projects', json={'name': 'Другой проект'}).json()
    assert (
        f.client.post(
            f'/api/projects/{other["id"]}/approval-decisions/preview',
            json={'requirement_ids': [req['id']]},
        ).status_code
        == 404
    )
    page = f.client.get(f'/project/{req["project_id"]}/approval-decisions')
    assert page.status_code == 200 and 'batchDecisionPage' in page.text


def test_all_approvals_publish_exact_revision_and_freeze_selected_branch(flow):
    f = flow
    req, url, proposal = f.create()
    config = f.configure(url, proposal)
    round_ = f.start(url, proposal, config)
    assert (
        f.client.put(
            url, json={'title': 'Changed', 'expected_revision_id': proposal['head_revision_id']}
        ).status_code
        == 409
    )
    assert (
        f.client.put(
            url + f'/proposals/{proposal["id"]}/approval-settings',
            json={'expected_version': config['version'], 'approver_ids': []},
        ).status_code
        == 409
    )
    other = f.client.post(
        url + '/proposals', json={'base_revision_id': proposal['head_revision_id']}
    ).json()
    assert (
        f.client.put(
            url + f'/proposals/{other["id"]}',
            json={'title': 'Other branch', 'expected_revision_id': other['head_revision_id']},
        ).status_code
        == 200
    )
    other_config = f.configure(url, other)
    blocked = f.client.post(
        url + f'/proposals/{other["id"]}/approval-rounds',
        json={
            'expected_revision_id': f.client.get(url + '/proposals').json()[1]['head_revision_id'],
            'expected_configuration_version': other_config['version'],
        },
    )
    assert blocked.status_code == 409
    assert f.vote(url, round_, 'alice', 'approve').json()['round']['state'] == 'open'
    assert f.client.get(url).json()['active_revision_id'] is None
    result = f.vote(url, round_, 'bob', 'approve')
    assert result.status_code == 201, result.text
    assert result.json()['round']['state'] == 'approved'
    current = f.client.get(url).json()
    assert current['active_revision_id'] == proposal['head_revision_id']
    assert current['title'] == 'Approve me'
    assert current['status'] == 'Черновик'  # User status is independent of approval.
    assert f.vote(url, round_, 'alice', 'reject', 'Late').status_code == 409


@pytest.mark.parametrize('action,outcome', [('return', 'returned'), ('reject', 'rejected')])
def test_all_first_negative_finishes_immediately(flow, action, outcome):
    f = flow
    req, url, proposal = f.create()
    round_ = f.start(url, proposal, f.configure(url, proposal))
    assert f.vote(url, round_, 'alice', action).status_code == 422
    assert f.vote(url, round_, 'alice', action, 'Reason').json()['round']['state'] == outcome
    assert f.vote(url, round_, 'bob', 'approve').status_code == 409
    assert f.client.get(url).json()['active_revision_id'] is None


def test_one_negative_does_not_prevent_approval_and_decision_cannot_change(flow):
    f = flow
    req, url, proposal = f.create()
    round_ = f.start(url, proposal, f.configure(url, proposal, 'one'))
    assert f.vote(url, round_, 'alice', 'reject', 'Concern').json()['round']['state'] == 'open'
    assert f.vote(url, round_, 'alice', 'approve').status_code == 409
    assert f.vote(url, round_, 'bob', 'approve').json()['round']['state'] == 'approved'
    details = f.client.get(url + f'/approval-rounds/{round_["id"]}').json()
    assert len(details['decisions']) == 2


def test_one_waits_for_all_negative_answers_and_rejection_wins(flow):
    f = flow
    req, url, proposal = f.create()
    round_ = f.start(url, proposal, f.configure(url, proposal, 'one', ('alice', 'bob', 'carol')))
    assert f.vote(url, round_, 'alice', 'return', 'Fix').json()['round']['state'] == 'open'
    assert f.vote(url, round_, 'bob', 'reject', 'No').json()['round']['state'] == 'open'
    assert f.vote(url, round_, 'carol', 'return', 'Fix too').json()['round']['state'] == 'rejected'


def test_review_return_requires_new_revision_rejection_requires_new_branch(flow):
    f = flow
    req, url, proposal = f.create('alice')
    config = f.configure(url, proposal, 'one', ('alice',))
    f.login('analyst')
    review_url = url + f'/proposals/{proposal["id"]}/reviews'
    start_url = url + f'/proposals/{proposal["id"]}/approval-rounds'
    start = {
        'expected_revision_id': proposal['head_revision_id'],
        'expected_configuration_version': config['version'],
    }
    assert f.client.post(start_url, json=start).status_code == 409
    assert (
        f.client.post(
            review_url,
            json={'expected_revision_id': proposal['head_revision_id'], 'action': 'return'},
        ).status_code
        == 422
    )
    assert (
        f.client.post(
            review_url,
            json={
                'expected_revision_id': proposal['head_revision_id'],
                'action': 'return',
                'comment': 'Add detail',
            },
        ).status_code
        == 201
    )
    assert (
        f.client.post(
            review_url,
            json={'expected_revision_id': proposal['head_revision_id'], 'action': 'accept'},
        ).status_code
        == 409
    )
    f.login('alice')
    assert (
        f.client.put(
            url,
            json={'description': 'Detail', 'expected_revision_id': proposal['head_revision_id']},
        ).status_code
        == 200
    )
    proposal = f.client.get(url + '/proposals').json()[0]
    f.login('analyst')
    assert (
        f.client.post(
            review_url,
            json={
                'expected_revision_id': proposal['head_revision_id'],
                'action': 'reject',
                'comment': 'Not needed',
            },
        ).status_code
        == 201
    )
    f.login('alice')
    assert (
        f.client.put(
            url, json={'title': 'Retry', 'expected_revision_id': proposal['head_revision_id']}
        ).status_code
        == 409
    )
    new = f.client.post(url + '/proposals', json={'base_revision_id': proposal['head_revision_id']})
    assert new.status_code == 201
    assert new.json()['review_state'] == 'analyst_review'
    assert len(f.client.get(review_url).json()) == 2


def test_owner_requirement_uses_owner_sources_not_original_author(flow):
    f = flow
    req, url, proposal = f.create('owner', ('owner2',))
    candidates = f.client.get(url + f'/proposals/{proposal["id"]}/approval-candidates').json()
    assert candidates == [{'id': f.users['owner2'].id, 'username': 'owner2', 'display_name': None}]
    config = f.configure(url, proposal, 'one', ('owner2',))
    f.login('analyst')
    assert (
        f.client.post(
            url + f'/proposals/{proposal["id"]}/reviews',
            json={'expected_revision_id': proposal['head_revision_id'], 'action': 'accept'},
        ).status_code
        == 201
    )
    round_ = f.start(url, proposal, config)
    assert f.vote(url, round_, 'owner', 'approve').status_code == 403
    assert f.vote(url, round_, 'owner2', 'approve').json()['round']['state'] == 'approved'


def test_mode_only_creator_and_analyst_can_assign_mixed_approvers(flow):
    f = flow
    req, url, proposal = f.create('analyst', ('owner',))
    f.login('analyst2')
    settings = url + f'/proposals/{proposal["id"]}/approval-settings'
    assert f.client.put(settings, json={'expected_version': 0, 'mode': 'all'}).status_code == 403
    config = f.client.put(
        settings,
        json={'expected_version': 0, 'approver_ids': [f.users['owner'].id, f.users['alice'].id]},
    )
    assert config.status_code == 200
    f.login('analyst')
    config = f.client.put(settings, json={'expected_version': 1, 'mode': 'all'}).json()
    round_ = f.start(url, proposal, config)
    assert f.vote(url, round_, 'owner', 'approve').json()['round']['state'] == 'open'
    assert f.vote(url, round_, 'alice', 'approve').json()['round']['state'] == 'approved'


def test_batch_decision_is_atomic_and_checks_settings(flow, monkeypatch):
    f = flow
    items = []
    for _ in range(2):
        req, url, proposal = f.create()
        items.append((url, f.start(url, proposal, f.configure(url, proposal, 'one'))))
    f.login('alice')
    payload = {'round_ids': [round_['id'] for url, round_ in items], 'action': 'approve'}
    original = SqlAlchemyHistoryRepository.add
    calls = 0

    def fail_second(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError('batch history failed')
        return original(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyHistoryRepository, 'add', fail_second)
        with pytest.raises(RuntimeError, match='batch history failed'):
            f.client.post(f.base + '/approval-decisions', json=payload)
    for url, round_ in items:
        details = f.client.get(url + f'/approval-rounds/{round_["id"]}').json()
        assert details['round']['state'] == 'open'
        assert details['decisions'] == []
        assert f.client.get(url).json()['active_revision_id'] is None
    assert f.client.post(f.base + '/approval-decisions', json=payload).status_code == 201
    for url, round_ in items:
        assert f.client.get(url).json()['active_revision_id'] == round_['revision_id']


def test_batch_mismatch_outsider_and_unassigned_are_rejected(flow):
    f = flow
    rounds = []
    for mode in ('all', 'one'):
        req, url, proposal = f.create()
        rounds.append((url, f.start(url, proposal, f.configure(url, proposal, mode))))
    f.login('alice')
    response = f.client.post(
        f.base + '/approval-decisions',
        json={'round_ids': [r['id'] for url, r in rounds], 'action': 'approve'},
    )
    assert response.status_code == 400
    assert all(
        f.client.get(url + f'/approval-rounds/{r["id"]}').json()['decisions'] == []
        for url, r in rounds
    )
    url, round_ = rounds[0]
    assert f.vote(url, round_, 'carol', 'approve').status_code == 403
    assert f.vote(url, round_, 'team', 'approve').status_code == 403
    f.login('stranger')
    assert (
        f.client.post(
            url + f'/approval-rounds/{round_["id"]}/decisions', json={'action': 'approve'}
        ).status_code
        == 404
    )


def test_accepted_review_is_invalidated_by_edit_and_stale_settings_cannot_start(flow):
    f = flow
    req, url, proposal = f.create('alice')
    config = f.configure(url, proposal, 'one', ('alice',))
    f.login('analyst')
    review_url = url + f'/proposals/{proposal["id"]}/reviews'
    assert (
        f.client.post(
            review_url,
            json={'expected_revision_id': proposal['head_revision_id'], 'action': 'accept'},
        ).status_code
        == 201
    )
    f.login('alice')
    assert (
        f.client.put(
            url, json={'title': 'New wording', 'expected_revision_id': proposal['head_revision_id']}
        ).status_code
        == 200
    )
    proposal = f.client.get(url + '/proposals').json()[0]
    f.login('analyst')
    body = {
        'expected_revision_id': proposal['head_revision_id'],
        'expected_configuration_version': config['version'],
    }
    start_url = url + f'/proposals/{proposal["id"]}/approval-rounds'
    assert f.client.post(start_url, json=body).status_code == 409
    assert (
        f.client.post(
            review_url,
            json={'expected_revision_id': proposal['head_revision_id'], 'action': 'accept'},
        ).status_code
        == 201
    )
    f.login('alice')
    updated = f.client.put(
        url + f'/proposals/{proposal["id"]}/approval-settings',
        json={'expected_version': config['version'], 'mode': 'all'},
    ).json()
    f.login('analyst')
    assert f.client.post(start_url, json=body).status_code == 409
    assert (
        f.client.post(
            start_url, json=body | {'expected_configuration_version': updated['version']}
        ).status_code
        == 201
    )


def test_live_role_revocation_and_foreign_project_cannot_record_decision(flow):
    f = flow
    req, url, proposal = f.create()
    round_ = f.start(url, proposal, f.configure(url, proposal))
    f.login()
    assert (
        f.client.put(
            f.base + f'/members/{f.users["alice"].id}/roles', json={'roles': ['team_member']}
        ).status_code
        == 200
    )
    assert f.vote(url, round_, 'alice', 'approve').status_code == 403
    f.login()
    other = f.client.post('/api/projects', json={'name': 'Foreign'}).json()['id']
    assert (
        f.client.post(
            f'/api/projects/{other}/approval-decisions',
            json={'round_ids': [round_['id']], 'action': 'approve'},
        ).status_code
        == 404
    )
    assert f.client.get(url + f'/approval-rounds/{round_["id"]}').json()['decisions'] == []


def test_concurrent_approvers_preserve_both_decisions(flow, login_client):
    f = flow
    req, url, proposal = f.create()
    round_ = f.start(url, proposal, f.configure(url, proposal))
    # Independent cookies and concurrent HTTP requests share the real migrated DB.
    with TestClient(f.app) as first, TestClient(f.app) as second:
        login_client(f.app, first, 'alice', is_system_admin=False)
        login_client(f.app, second, 'bob', is_system_admin=False)
        barrier = Barrier(2)

        def vote(client):
            barrier.wait(timeout=10)
            return client.post(
                url + f'/approval-rounds/{round_["id"]}/decisions', json={'action': 'approve'}
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(vote, [first, second]))
        assert [response.status_code for response in results] == [201, 201]
        details = first.get(url + f'/approval-rounds/{round_["id"]}').json()
        assert details['round']['state'] == 'approved'
        assert len(details['decisions']) == 2
