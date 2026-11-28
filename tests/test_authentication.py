"""Границы аутентификации, отзыва сеанса и авторства."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from tracereq.application.authentication import AuthenticationService, token_digest
from tracereq.domain.identity import ExternalIdentity
from tracereq.infrastructure.persistence.models import Base, LoginSessionRow, UserRow
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.settings import Settings
from tracereq.web.app import create_app
from tracereq.web.identity_provider import LoginRejected, LoginUnavailable


@pytest.mark.parametrize(
    ('method', 'path'),
    [
        ('GET', '/api/projects'),
        ('POST', '/api/projects'),
        ('PUT', '/api/projects/1'),
        ('DELETE', '/api/projects/1'),
        ('GET', '/api/projects/1/requirements'),
        ('POST', '/api/projects/1/requirements'),
        ('GET', '/api/projects/1/requirements/1'),
        ('PUT', '/api/projects/1/requirements/1'),
        ('DELETE', '/api/projects/1/requirements/1'),
        ('GET', '/api/projects/1/requirements/1/history'),
        ('POST', '/api/projects/1/links'),
        ('DELETE', '/api/links/1'),
        ('GET', '/api/projects/1/matrix'),
        ('GET', '/api/projects/1/export/matrix'),
        ('GET', '/auth/me'),
        ('POST', '/auth/logout'),
        ('GET', '/api/access'),
        ('GET', '/api/users'),
        ('PUT', '/api/users/1/project-creation'),
        ('GET', '/api/projects/1/members'),
        ('GET', '/api/projects/1/member-candidates'),
        ('POST', '/api/projects/1/members'),
        ('DELETE', '/api/projects/1/members/1'),
        ('PUT', '/api/projects/1/members/1/roles'),
    ],
)
def test_anonymous_subject_operations_require_login(app, method, path):
    with TestClient(app) as anonymous:
        response = anonymous.request(method, path)
        assert response.status_code == 401
        assert response.json() == {'error': 'Требуется вход в систему'}
        assert response.headers['cache-control'] == 'no-store'


def test_anonymous_html_shows_login_and_does_not_load_projects(app):
    with TestClient(app) as anonymous:
        page = anonymous.get('/')
        assert 'href="/auth/login"' in page.text
        assert 'projects.js' not in page.text
        response = anonymous.get('/project/123', follow_redirects=False)
        assert response.status_code == 303
        assert response.headers['location'] == '/'
        assert anonymous.get('/static/js/auth.js').status_code == 200


@pytest.mark.parametrize('header', ['', 'incorrect'])
def test_mutations_require_session_csrf_token(client, header):
    response = client.post(
        '/api/projects', json={'name': 'Forbidden'}, headers={'X-CSRF-Token': header}
    )
    assert response.status_code == 403
    assert client.get('/api/projects').json() == []
    assert client.post('/auth/logout', headers={'X-CSRF-Token': header}).status_code == 403
    assert client.get('/auth/me').status_code == 200


def test_logout_revokes_cookie_and_cookie_replay_is_rejected(client):
    token = client.cookies.get('tracereq_session')
    response = client.post('/auth/logout')
    assert response.status_code == 200
    assert response.json()['redirect_url'].startswith('http://localhost:8080/')
    assert 'Max-Age=0' in response.headers['set-cookie']
    client.cookies.set('tracereq_session', token)
    assert client.get('/auth/me').status_code == 401


def test_expired_and_forged_sessions_are_rejected(client, app):
    token = client.cookies.get('tracereq_session')
    with app.state.session_factory.begin() as session:
        session.execute(
            update(LoginSessionRow)
            .where(LoginSessionRow.token_digest == token_digest(token))
            .values(expires_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=1))
        )
    assert client.get('/auth/me').status_code == 401
    client.cookies.set('tracereq_session', 'forged')
    assert client.get('/api/projects').status_code == 401


def test_identity_uses_issuer_and_subject_instead_of_username(client, app, login_as):
    original = login_as('Original', subject='stable-subject')
    renamed = login_as('Renamed', subject='stable-subject')
    assert renamed.user.id == original.user.id
    same_username = login_as('Renamed', subject='other-subject')
    assert same_username.user.id != original.user.id
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        identity = ExternalIdentity(
            'https://other-issuer.test',
            'stable-subject',
            'Renamed',
            datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=5),
        )
        _, other_issuer = AuthenticationService(uow).login(identity, 3600)
    assert other_issuer.user.id != original.user.id


def test_server_session_stores_only_token_digest(client, app):
    token = client.cookies.get('tracereq_session')
    with app.state.session_factory() as session:
        row = session.get(LoginSessionRow, token_digest(token))
        assert row is not None
        assert row.token_digest != token
        assert len(row.token_digest) == 64


@pytest.mark.parametrize(
    ('method', 'field'),
    [
        ('POST', 'author'),
        ('POST', 'author_user_id'),
        ('PUT', 'author'),
        ('PUT', 'author_user_id'),
        ('PUT', 'changed_by'),
        ('PUT', 'changed_by_user_id'),
        ('DELETE', 'deleted_by'),
    ],
)
def test_client_cannot_supply_actor_fields(client, project, requirement_factory, method, field):
    requirement = requirement_factory()
    prefix = f'/api/projects/{project["id"]}/requirements'
    payload = {'title': 'New', 'requirement_type': 'Бизнес-требование', field: 'someone else'}
    path = prefix if method == 'POST' else f'{prefix}/{requirement["id"]}'
    if method == 'DELETE':
        payload = {field: 'someone else'}
    response = client.request(method, path, json=payload)
    assert response.status_code == 422
    assert client.get(f'{prefix}/{requirement["id"]}').json()['author'] == 'test-user'


def test_author_id_survives_username_change(client, project, requirement_factory, login_as):
    author = login_as('Old name', subject='same-person')
    requirement = requirement_factory()
    login_as('New name', subject='same-person')
    prefix = f'/api/projects/{project["id"]}/requirements/{requirement["id"]}'
    head = client.get(f'{prefix}/proposals').json()[0]['head_revision_id']
    response = client.put(prefix, json={'title': 'Changed', 'expected_revision_id': head}).json()
    assert response['author_user_id'] == author.user.id
    assert response['author'] == 'Old name'
    history = client.get(prefix + '/history').json()
    assert history[0]['changed_by_user_id'] == author.user.id
    assert history[0]['changed_by'] == 'New name'


def test_login_redirect_has_state_nonce_and_pkce_and_fixed_callback(app):
    with TestClient(app) as anonymous:
        response = anonymous.get(
            '/auth/login', follow_redirects=False, headers={'Host': 'evil.test'}
        )
        assert response.status_code == 302
        url = urlsplit(response.headers['location'])
        assert url.netloc == 'localhost:8080'
        query = parse_qs(url.query)
        assert query['redirect_uri'] == ['http://localhost:5000/auth/callback']
        assert query['code_challenge_method'] == ['S256']
        assert query['state'] and query['nonce'] and query['code_challenge']
        assert 'httponly' in response.headers['set-cookie'].lower()
        assert 'samesite=lax' in response.headers['set-cookie'].lower()


def test_callback_without_login_flow_cannot_create_session(app):
    with TestClient(app) as anonymous:
        response = anonymous.get('/auth/callback?code=forged&state=forged')
        assert response.status_code == 401
        assert not anonymous.cookies.get('tracereq_session')


@pytest.mark.parametrize('error', [LoginRejected, LoginUnavailable])
def test_provider_errors_do_not_create_user_or_expose_details(error):
    class FailingProvider:
        async def complete_login(self, request):
            raise error('sensitive provider response')

    app = create_app(
        Settings(_env_file=None, database_url='sqlite:///:memory:'),
        identity_provider=FailingProvider(),
    )
    with TestClient(app) as anonymous:
        Base.metadata.create_all(app.state.session_factory.kw['bind'])
        response = anonymous.get('/auth/callback?code=invalid&state=invalid')
        assert response.status_code == (503 if error is LoginUnavailable else 401)
        assert 'sensitive provider response' not in response.text
        assert not anonymous.cookies.get('tracereq_session')
        with app.state.session_factory() as session:
            assert session.scalar(select(func.count()).select_from(UserRow)) == 0


def test_display_name_updates_existing_identity_and_is_available_to_member_forms(
    client, app, login_as, project
):

    principal = login_as('stable-login', is_system_admin=False)
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        _, updated = AuthenticationService(uow).login(
            ExternalIdentity(
                principal.user.issuer,
                principal.user.subject,
                principal.user.username,
                utc_now_for_profile(),
                display_name='  Ирина Соколова  ',
            ),
            3600,
        )
    assert updated.user.id == principal.user.id
    assert updated.user.display_name == 'Ирина Соколова'
    login_as('test-user')
    prefix = f'/api/projects/{project["id"]}'
    assert client.post(prefix + '/members', json={'user_id': updated.user.id}).status_code == 201
    assert (
        next(
            item
            for item in client.get(prefix + '/members').json()
            if item['user']['id'] == updated.user.id
        )['user']['display_name']
        == 'Ирина Соколова'
    )
    assert (
        next(item for item in client.get('/api/users').json() if item['id'] == updated.user.id)[
            'display_name'
        ]
        == 'Ирина Соколова'
    )
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        _, renamed = AuthenticationService(uow).login(
            ExternalIdentity(
                principal.user.issuer,
                principal.user.subject,
                principal.user.username,
                utc_now_for_profile(),
                display_name='Ирина Новая',
            ),
            3600,
        )
    assert renamed.user.id == principal.user.id
    assert renamed.user.display_name == 'Ирина Новая'
    assert (
        next(
            item
            for item in client.get(prefix + '/member-candidates').json()
            if item['id'] == updated.user.id
        )['display_name']
        == 'Ирина Новая'
    )


def utc_now_for_profile():
    return datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
