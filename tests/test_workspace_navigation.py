"""Project context and system administration must remain distinct in the shared UI."""

from html.parser import HTMLParser

import pytest


class Navigation(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = []
        self.in_nav = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'nav':
            self.in_nav = True
        if tag == 'a' and self.in_nav:
            self.links.append(attrs['href'])

    def handle_endtag(self, tag):
        if tag == 'nav':
            self.in_nav = False


def join_project(client, login_as, project_id, roles):
    user = login_as('participant', is_system_admin=False)
    login_as('test-user')
    prefix = f'/api/projects/{project_id}'
    assert client.post(prefix + '/members', json={'user_id': user.user.id}).status_code == 201
    assert (
        client.put(prefix + f'/members/{user.user.id}/roles', json={'roles': roles}).status_code
        == 200
    )
    return login_as('participant', is_system_admin=False)


def test_global_projects_and_administrator_settings(client, login_as):
    page = client.get('/')
    assert page.status_code == 200
    assert Navigation(page.text).links == ['/']
    assert 'trq-project-roles' not in page.text
    assert 'href="/administration/settings"' in page.text
    assert client.get('/administration/settings').status_code == 200
    assert client.get('/administration/users').status_code == 200

    login_as('ordinary', is_system_admin=False)
    page = client.get('/')
    assert Navigation(page.text).links == ['/']
    assert '/administration/settings' not in page.text
    assert client.get('/administration/settings').status_code == 403
    assert 'id="btnCreate"' not in page.text


def test_combined_project_roles_and_project_isolation(client, login_as, project):
    other = client.post('/api/projects', json={'name': 'Another project'}).json()
    join_project(client, login_as, project['id'], ['lead_analyst', 'product_owner'])
    prefix = f'/project/{project["id"]}'
    page = client.get(prefix)
    assert page.status_code == 200
    links = Navigation(page.text).links
    assert prefix + '/members' in links
    assert prefix + '/catalogs' in links
    assert prefix + '/settings' in links
    assert '<strong>Главный аналитик</strong>' in page.text
    assert '<strong>Владелец продукта</strong>' in page.text
    assert '/administration/settings' not in page.text
    for suffix in ['', '/members', '/catalogs', '/settings']:
        assert client.get(f'/project/{other["id"]}' + suffix).status_code == 404
    result = client.get('/api/projects').json()
    assert len(result) == 1
    assert set(result[0]['roles']) == {'lead_analyst', 'product_owner'}
    assert client.get(prefix + '/settings').status_code == 200


def test_basic_member_has_no_management_links(client, login_as, project):
    join_project(client, login_as, project['id'], [])
    prefix = f'/project/{project["id"]}'
    page = client.get(prefix)
    assert page.status_code == 200
    assert Navigation(page.text).links == [
        prefix,
        prefix + '?view=matrix',
        prefix + '?view=mindmap',
        prefix + '/archive',
    ]
    assert '<strong>Прочий участник команды</strong>' in page.text
    assert client.get(prefix + '/settings').status_code == 403
    assert client.get('/api/projects').json()[0]['roles'] == ['team_member']


def test_admin_without_membership_keeps_system_access(client, login_as, project):
    login_as('another-admin')
    prefix = f'/project/{project["id"]}'
    page = client.get(prefix + '/catalogs')
    assert page.status_code == 200
    assert 'href="/administration/settings"' in page.text
    assert '<strong>Системный администратор</strong>' in page.text
    assert '<strong>Главный аналитик</strong>' not in page.text
    assert client.get(prefix + '/members').status_code == 200
    assert client.get(prefix + '/settings').status_code == 200
    assert client.get('/api/projects').json()[0]['roles'] == []


@pytest.mark.parametrize(
    ('query', 'view', 'container', 'title'),
    [
        ('', 'grid', 'gridView', 'Требования'),
        ('?view=unknown', 'grid', 'gridView', 'Требования'),
        ('?view=matrix', 'matrix', 'matrixView', 'Матрица трассировки'),
        ('?view=mindmap', 'mindmap', 'mindMapView', 'Граф связей'),
    ],
)
def test_project_view_is_consistent_before_scripts_load(
    client, project, query, view, container, title
):
    path = f'/project/{project["id"]}'
    html = client.get(path + query).text
    assert f'<title>{title} — TraceReq</title>' in html
    assert f'<h1 id="workspaceViewTitle">{title}</h1>' in html
    assert f'data-view="{view}"' in html
    assert f'id="{container}" class="view-container active"' in html
    assert html.count('class="view-container active"') == 1
    target = path if view == 'grid' else f'{path}?view={view}'
    assert f'href="{target}" aria-current="page"' in html
    assert html.count('data-project-name') == 1
    assert ('class="trq-list-filters" hidden' in html) == (view != 'grid')
    assert ('class="export-actions" hidden' in html) == (view != 'matrix')


def test_admin_adds_member_with_combined_roles_atomically(client, login_as, project):
    candidate = login_as('new-participant', is_system_admin=False)
    login_as('test-user')
    prefix = f'/api/projects/{project["id"]}'
    payload = {'user_id': candidate.user.id, 'roles': ['analyst', 'product_owner']}
    assert client.post(prefix + '/members', json=payload).status_code == 201
    member = next(
        item
        for item in client.get(prefix + '/members').json()
        if item['user']['id'] == candidate.user.id
    )
    assert set(member['roles']) == {'analyst', 'product_owner'}
    # Retrying an add must not overwrite an existing participant's roles.
    assert client.post(prefix + '/members', json={**payload, 'roles': []}).status_code == 201
    member = next(
        item
        for item in client.get(prefix + '/members').json()
        if item['user']['id'] == candidate.user.id
    )
    assert set(member['roles']) == {'analyst', 'product_owner'}


def test_rendered_assets_have_content_versions_and_are_available(client, project):
    import re

    pages = [
        '/',
        '/administration/settings',
        f'/project/{project["id"]}',
        f'/project/{project["id"]}/members',
        f'/project/{project["id"]}/catalogs',
        f'/project/{project["id"]}/settings',
        f'/project/{project["id"]}/graph',
    ]
    assets = set()
    for path in pages:
        response = client.get(path)
        assert response.status_code == 200
        urls = re.findall(r'(?:src|href)="(http://testserver/static/[^"\s]+)"', response.text)
        assert urls
        assert all(re.search(r'\?v=[0-9a-f]{12}$', url) for url in urls)
        assets.update(urls)
    for url in assets:
        assert client.get(url).status_code == 200
