"""Full requirement pages use the same project boundary as the API."""


def test_full_page_and_create_form_share_workspace(client, project, requirement_factory):
    requirement = requirement_factory(title='Полная карточка')
    prefix = f'/project/{project["id"]}/requirements'
    page = client.get(prefix + f'/{requirement["id"]}')
    assert page.status_code == 200
    assert f'Требование #{requirement["id"]} — TraceReq' in page.text
    assert 'window.FULL_REQUIREMENT_PAGE = true;' in page.text
    assert f'window.INITIAL_REQUIREMENT_ID = {requirement["id"]};' in page.text
    assert 'js/requirement-workspace.js' in page.text
    assert 'js/requirement-form.js' in page.text
    assert 'id="detailModal"' not in page.text
    assert 'id="requirementModal"' not in page.text
    create = client.get(prefix + '/new')
    assert create.status_code == 200
    assert 'window.NEW_REQUIREMENT_PAGE = true;' in create.text
    assert 'window.INITIAL_REQUIREMENT_ID = null;' in create.text
    listing = client.get(f'/project/{project["id"]}')
    assert 'window.FULL_REQUIREMENT_PAGE = false;' in listing.text
    assert 'id="requirementWorkspace"' in listing.text


def test_full_page_rejects_foreign_project_and_missing_requirement(
    client, project, requirement_factory, login_as
):
    requirement = requirement_factory()
    other = client.post('/api/projects', json={'name': 'Другой проект'}).json()
    assert client.get(f'/project/{other["id"]}/requirements/{requirement["id"]}').status_code == 404
    assert client.get(f'/project/{project["id"]}/requirements/99999').status_code == 404
    login_as('outsider', is_system_admin=False)
    for suffix in ['new', str(requirement['id'])]:
        assert client.get(f'/project/{project["id"]}/requirements/{suffix}').status_code == 404


def test_reader_can_view_but_cannot_open_create_page(
    client, project, requirement_factory, login_as
):
    requirement = requirement_factory()
    reader = login_as('reader', is_system_admin=False)
    login_as('test-user')
    assert (
        client.post(
            f'/api/projects/{project["id"]}/members', json={'user_id': reader.user.id}
        ).status_code
        == 201
    )
    login_as('reader', is_system_admin=False)
    assert (
        client.get(f'/project/{project["id"]}/requirements/{requirement["id"]}').status_code == 200
    )
    assert client.get(f'/project/{project["id"]}/requirements/new').status_code == 403
    assert (
        client.get(f'/api/projects/{project["id"]}/requirements/{requirement["id"]}').json()[
            'requires_my_decision'
        ]
        is False
    )
