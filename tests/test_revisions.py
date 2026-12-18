"""Контракты редакций, каталогов, источников и обсуждения на обеих СУБД."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select

from tracereq.domain.enums import RequirementType
from tracereq.infrastructure.persistence.links import SqlAlchemyLinkRepository
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.models import RequirementRow
from tracereq.web.app import create_app


@pytest.fixture
def env(migrated_settings, login_client):
    upgrade_database(migrated_settings)
    app = create_app(migrated_settings)
    with TestClient(app) as client:

        def login(name='admin', admin=True):
            return login_client(app, client, name, is_system_admin=admin)

        login()
        project = client.post('/api/projects', json={'name': 'Versions'}).json()
        base = f'/api/projects/{project["id"]}'

        def member(name, roles=()):
            user = login(name, False).user
            login()
            assert client.post(base + '/members', json={'user_id': user.id}).status_code == 201
            assert (
                client.put(
                    base + f'/members/{user.id}/roles', json={'roles': list(roles)}
                ).status_code
                == 200
            )
            return user

        yield app, client, base, login, member


def create(client, base, **fields):
    response = client.post(
        base + '/requirements',
        json={'title': 'Initial', 'requirement_type': 'Бизнес-требование'} | fields,
    )
    assert response.status_code == 201, response.text
    return response.json()


def head(client, url, proposal_id=None):
    proposals = client.get(url + '/proposals').json()
    proposal = next((p for p in proposals if p['id'] == proposal_id), proposals[0])
    return proposal['head_revision_id']


def test_independent_branches_conflicts_and_immutable_snapshots(env):
    app, client, base, login, member = env
    req = create(client, base)
    url = base + f'/requirements/{req["id"]}'
    initial = head(client, url)
    branch = client.post(url + '/proposals', json={'base_revision_id': initial}).json()
    assert branch['id'] != req['primary_proposal_id']
    updated = client.put(
        url + f'/proposals/{branch["id"]}',
        json={'title': 'Alternative', 'expected_revision_id': branch['head_revision_id']},
    )
    assert updated.status_code == 200
    assert client.get(url).json()['title'] == 'Initial'
    assert client.get(url + f'/revisions/{initial}').json()['content']['title'] == 'Initial'
    history_count = len(client.get(url + '/history').json())
    conflict = client.put(
        url + f'/proposals/{branch["id"]}',
        json={'title': 'Lost update', 'expected_revision_id': branch['head_revision_id']},
    )
    assert conflict.status_code == 409
    assert len(client.get(url + '/history').json()) == history_count
    assert len(client.get(url + '/revisions').json()) == 3
    assert client.put(url, json={'title': 'Missing lock'}).status_code == 400
    assert (
        client.put(url, json={'title': 'Primary', 'expected_revision_id': initial}).status_code
        == 200
    )
    assert client.get(url).json()['title'] == 'Primary'
    assert client.get(url).json()['active_revision_id'] is None
    # Seed a consistent active projection; proposed saves never replace its content.
    current_head = head(client, url)
    with app.state.session_factory() as session:
        row = session.scalar(select(RequirementRow).where(RequirementRow.id == req['id']))
        row.active_revision_id = current_head
        session.commit()
    assert (
        client.put(
            url, json={'title': 'Next proposal', 'expected_revision_id': current_head}
        ).status_code
        == 200
    )
    assert client.get(url).json()['title'] == 'Primary'
    assert client.delete(url + f'/revisions/{initial}').status_code == 405
    assert client.delete(url).status_code == 200
    assert client.delete(base).status_code == 200


def test_stakeholder_own_branches_role_selection_and_scope(env):
    app, client, base, login, member = env
    alice = member('alice', ['external_stakeholder', 'analyst'])
    member('bob', ['external_stakeholder'])
    login('alice', False)
    payload = {'title': 'Proposal', 'requirement_type': 'Бизнес-требование'}
    assert client.post(base + '/requirements', json=payload).status_code == 400
    assert (
        client.post(
            base + '/requirements', json=payload | {'creator_role': 'system_admin'}
        ).status_code
        == 403
    )
    own = create(client, base, creator_role='external_stakeholder')
    analyst = create(client, base, creator_role='analyst')
    url = base + f'/requirements/{own["id"]}'
    assert own['author_user_id'] == alice.id
    assert client.get(url + '/proposals').json()[0]['review_state'] == 'analyst_review'
    login()
    branch = client.post(url + '/proposals', json={'base_revision_id': head(client, url)}).json()
    # Remove analyst role: stakeholder still edits another author's branch of own requirement.
    client.put(base + f'/members/{alice.id}/roles', json={'roles': ['external_stakeholder']})
    login('alice', False)
    assert (
        client.put(
            url + f'/proposals/{branch["id"]}',
            json={'title': 'Own branch', 'expected_revision_id': branch['head_revision_id']},
        ).status_code
        == 200
    )
    other = base + f'/requirements/{analyst["id"]}'
    assert client.put(other, json={'title': 'Forbidden'}).status_code == 403
    login('bob', False)
    assert client.put(url, json={'title': 'Forbidden'}).status_code == 403
    login('outsider', False)
    for path in (
        url + '/proposals',
        url + '/revisions',
        base + '/source-candidates',
        base + '/catalogs/status',
    ):
        assert client.get(path).status_code == 404


def test_catalog_identity_history_and_sources(env):
    app, client, base, login, member = env
    source = member('Source')
    entry = client.post(base + '/catalogs/requirement_type', json={'name': 'Custom'}).json()
    response = client.post(
        base + '/requirements',
        json={
            'title': 'Custom',
            'requirement_type_id': entry['id'],
            'source_user_ids': [source.id],
        },
    )
    assert response.status_code == 201, response.text
    req = response.json()
    url = base + f'/requirements/{req["id"]}'
    initial = head(client, url)
    assert req['sources'] == [{'user_id': source.id, 'username': 'Source'}]
    assert (
        client.put(
            base + f'/catalogs/requirement_type/{entry["id"]}',
            json={'name': 'Renamed', 'is_active': False},
        ).status_code
        == 200
    )
    assert client.get(url).json()['requirement_type'] == 'Renamed'
    assert (
        client.get(url + f'/revisions/{initial}').json()['content']['requirement_type'] == 'Custom'
    )
    assert (
        client.put(
            url, json={'title': 'Retain disabled', 'expected_revision_id': initial}
        ).status_code
        == 200
    )
    assert (
        client.post(
            base + '/requirements', json={'title': 'New', 'requirement_type_id': entry['id']}
        ).status_code
        == 400
    )
    assert client.delete(base + f'/members/{source.id}').status_code == 200
    current = head(client, url)
    assert (
        client.put(
            url, json={'description': 'Keep old source', 'expected_revision_id': current}
        ).status_code
        == 200
    )
    assert client.get(url).json()['sources'] == req['sources']
    current = head(client, url)
    assert (
        client.put(url, json={'source_user_ids': [], 'expected_revision_id': current}).status_code
        == 200
    )
    current = head(client, url)
    assert (
        client.put(
            url, json={'source_user_ids': [source.id], 'expected_revision_id': current}
        ).status_code
        == 400
    )
    assert client.get(url + f'/revisions/{initial}').json()['content']['sources'] == req['sources']
    login('Source', False)
    assert client.get(base + '/catalogs/status').status_code == 404


def test_comments_are_trusted_immutable_and_paginated(env):
    app, client, base, login, member = env
    req = create(client, base)
    url = base + f'/requirements/{req["id"]}'
    user = member('Commenter')
    login('Commenter', False)
    for text in ('First', '<script>hello</script>', 'Third'):
        response = client.post(url + '/comments', json={'text': text})
        assert response.status_code == 201
        assert response.json()['author_user_id'] == user.id
    assert (
        client.post(url + '/comments', json={'text': 'fake', 'author_user_id': 1}).status_code
        == 422
    )
    assert client.post(url + '/comments', json={'text': ' '}).status_code == 422
    page = client.get(url + '/comments?limit=2').json()
    assert [item['text'] for item in page['items']] == ['<script>hello</script>', 'Third']
    old = client.get(url + f'/comments?limit=2&before_id={page["next_before_id"]}').json()
    assert old['items'][0]['text'] == 'First'
    assert old['next_before_id'] is None
    assert client.put(
        url + f'/comments/{page["items"][0]["id"]}', json={'text': 'edit'}
    ).status_code in (404, 405)
    assert len(client.get(url + '/revisions').json()) == 1
    login('outsider', False)
    assert client.get(url + '/comments').status_code == 404
    assert client.post(url + '/comments', json={'text': 'no'}).status_code == 404


def test_catalog_permissions_and_project_scoping(env):
    app, client, base, login, member = env
    member('lead', ['lead_analyst'])
    member('analyst', ['analyst'])
    member('owner', ['product_owner'])
    for role in ('analyst', 'owner'):
        login(role, False)
        assert client.get(base + '/catalogs/status').status_code == 200
        assert client.post(base + '/catalogs/status', json={'name': 'No'}).status_code == 403
    login('lead', False)
    entry = client.post(base + '/catalogs/status', json={'name': 'Lead status'})
    assert entry.status_code == 201
    assert client.get(base.replace('/api/projects/', '/project/') + '/catalogs').status_code == 200
    login()
    other = client.post('/api/projects', json={'name': 'Other'}).json()['id']
    assert (
        client.post(
            f'/api/projects/{other}/requirements',
            json={'title': 'No', 'requirement_type_id': entry.json()['id']},
        ).status_code
        == 400
    )
    assert (
        client.put(
            base + f'/catalogs/priority/{entry.json()["id"]}', json={'name': 'Wrong kind'}
        ).status_code
        == 404
    )
    assert client.post(base + '/catalogs/status', json={'name': 'Lead status'}).status_code == 409


def test_requirement_page_filters_and_cross_project_isolation(env):
    app, client, base, login, member = env
    first = create(client, base, title='Find this')
    create(client, base, title='Other')
    response = client.get(base + '/requirements?limit=1')
    assert response.headers['X-Total-Count'] == '2'
    assert response.json()[0]['id'] == first['id']
    assert client.get(base + '/requirements?limit=1&offset=1').json()[0]['title'] == 'Other'
    assert client.get(base + '/requirements?search=Find').json()[0]['id'] == first['id']
    assert client.get(base + '/requirements?search=%').json() == []
    assert client.get(base + '/requirements?limit=101').status_code == 422


def test_ten_thousand_requirements_page_stays_bounded(env):
    app, client, base, login, member = env
    project_id = int(base.rsplit('/', 1)[-1])
    # Synthetic data measures the list contract, not creation throughput.
    with app.state.session_factory() as session:
        session.execute(
            insert(RequirementRow),
            [
                {
                    'project_id': project_id,
                    'title': f'Bulk {i:05d}',
                    'requirement_type': RequirementType.BUSINESS,
                }
                for i in range(10_000)
            ],
        )
        # Before commit PostgreSQL cannot auto-analyze this batch. A join of all pairs
        # used to take minutes even when the links table was empty.
        if session.get_bind().dialect.name == 'postgresql':
            page = session.scalars(
                select(RequirementRow.id).order_by(RequirementRow.id.desc()).limit(100)
            ).all()
            session.connection().exec_driver_sql("SET LOCAL statement_timeout = '5s'")
            links = SqlAlchemyLinkRepository(session)
            assert links.list_for_requirements(page[:1]) == []
            assert links.list_for_requirements(page) == []
        session.commit()
    response = client.get(base + '/requirements?offset=9900')
    assert response.status_code == 200
    assert response.headers['X-Total-Count'] == '10000'
    assert len(response.json()) == 100
    assert response.json()[0]['title'] == 'Bulk 09900'
    assert client.get(base + '/requirements?search=Bulk%2009999').json()[0]['title'] == 'Bulk 09999'
