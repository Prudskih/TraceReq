"""List counts and personal pending decisions are computed across the project."""


def test_search_description_id_and_counts_across_pages(client, project, requirement_factory):
    first = requirement_factory(title='First', description='needle in description')
    second = requirement_factory(
        title='needle in title', requirement_type='Функциональное требование'
    )
    requirement_factory(title='Not matching')
    base = f'/api/projects/{project["id"]}/requirements'
    page = client.get(base, params={'search': 'needle', 'limit': 1, 'offset': 1})
    assert page.status_code == 200, page.text
    assert page.headers['X-Total-Count'] == '2'
    assert [r['id'] for r in page.json()] == [second['id']]
    summary = client.get(base + '/summary', params={'search': 'needle'}).json()
    assert summary['total'] == 2
    assert sorted(summary['types'].values()) == [1, 1]
    assert client.get(base, params={'search': f'#{first["id"]}'}).json()[0]['id'] == first['id']
    literal = client.get(base, params={'search': '%'}).json()
    assert literal == []


def test_pending_decisions_are_personal_and_exclude_completed_votes(client, project, login_as):
    prefix = f'/api/projects/{project["id"]}'
    first = login_as('first', is_system_admin=False)
    second = login_as('second', is_system_admin=False)
    login_as('test-user')
    for user in [first, second]:
        client.post(prefix + '/members', json={'user_id': user.user.id})
        client.put(
            prefix + f'/members/{user.user.id}/roles', json={'roles': ['external_stakeholder']}
        )
    req = client.post(
        prefix + '/requirements',
        json={'title': 'Decision', 'requirement_type': 'Бизнес-требование'},
    ).json()
    url = prefix + f'/requirements/{req["id"]}'
    proposal = client.get(url + '/proposals').json()[0]
    branch = url + f'/proposals/{proposal["id"]}'
    config = client.put(
        branch + '/approval-settings',
        json={
            'expected_version': 0,
            'mode': 'all',
            'approver_ids': [first.user.id, second.user.id],
        },
    ).json()
    started = client.post(
        branch + '/approval-rounds',
        json={
            'expected_revision_id': proposal['head_revision_id'],
            'expected_configuration_version': config['version'],
        },
    )
    assert started.status_code == 201, started.text
    round_ = started.json()
    for user in ['first', 'second']:
        login_as(user, is_system_admin=False)
        assert client.get(prefix + '/requirements/summary').json()['pending_count'] == 1
        page = client.get(prefix + '/requirements', params={'pending_decision': True}).json()
        assert len(page) == 1 and page[0]['requires_my_decision']
        assert client.get(url).json()['requires_my_decision'] is True
    login_as('first', is_system_admin=False)
    assert (
        client.post(
            url + f'/approval-rounds/{round_["id"]}/decisions', json={'action': 'approve'}
        ).status_code
        == 201
    )
    assert client.get(prefix + '/requirements', params={'pending_decision': True}).json() == []
    assert client.get(prefix + '/requirements/summary').json()['pending_count'] == 0
    assert client.get(url).json()['requires_my_decision'] is False
    login_as('second', is_system_admin=False)
    assert client.get(prefix + '/requirements/summary').json()['pending_count'] == 1
    login_as('test-user')
    assert client.get(prefix + '/requirements/summary').json()['pending_count'] == 0


def test_summary_cannot_disclose_another_project(client, project, login_as):
    login_as('outsider', is_system_admin=False)
    assert client.get(f'/api/projects/{project["id"]}/requirements/summary').status_code == 404
