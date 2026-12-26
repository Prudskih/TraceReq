"""Реальный Authorization Code flow с временной учётной записью в тестовом Keycloak."""

import os
import secrets
import uuid
from datetime import datetime
from html.parser import HTMLParser
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis import Redis
from sqlalchemy import update

from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.models import LoginSessionRow
from tracereq.web.app import create_app


class LoginForm(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.action = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'form' and attributes.get('id') == 'kc-form-login':
            self.action = attributes['action']


class LocalhostCookiePolicy(DefaultCookiePolicy):
    def return_ok_secure(self, cookie, request):
        # Match browser behaviour for Secure cookies on http://localhost.
        # The exception is limited to localhost; other hosts keep the normal policy.
        if urlsplit(request.get_full_url()).hostname == 'localhost':
            return True
        return super().return_ok_secure(cookie, request)


@pytest.fixture(params=[False, True], ids=['regular-user', 'system-admin'])
def keycloak_account(request):
    url = os.environ.get('TRACEREQ_TEST_KEYCLOAK_URL')
    if not url:
        pytest.skip('Set TRACEREQ_TEST_KEYCLOAK_URL for real Keycloak integration')
    if not os.environ.get('TRACEREQ_TEST_REDIS_URL'):
        pytest.skip('Set TRACEREQ_TEST_REDIS_URL for real Keycloak integration')
    if not os.environ.get('KEYCLOAK_ADMIN_PASSWORD') or not os.environ.get('OIDC_CLIENT_SECRET'):
        pytest.fail('Set KEYCLOAK_ADMIN_PASSWORD and OIDC_CLIENT_SECRET for the test realm')
    username = f'tracereq-test-{uuid.uuid4().hex}'
    password = secrets.token_urlsafe(24)
    with httpx.Client(base_url=url, timeout=20, trust_env=False) as admin:
        response = admin.post(
            '/realms/master/protocol/openid-connect/token',
            data={
                'grant_type': 'password',
                'client_id': 'admin-cli',
                'username': os.environ.get('KEYCLOAK_ADMIN_USERNAME', 'admin'),
                'password': os.environ['KEYCLOAK_ADMIN_PASSWORD'],
            },
        )
        response.raise_for_status()
        admin.headers['Authorization'] = 'Bearer ' + response.json()['access_token']
        response = admin.post(
            '/admin/realms/tracereq/users',
            json={
                'username': username,
                'enabled': True,
                'firstName': 'TraceReq',
                'lastName': 'Test',
                'email': username + '@example.test',
                'emailVerified': True,
                'credentials': [{'type': 'password', 'value': password, 'temporary': False}],
            },
        )
        assert response.status_code == 201
        location = response.headers['location']
        try:
            if request.param:
                clients = admin.get(
                    '/admin/realms/tracereq/clients', params={'clientId': 'tracereq-web'}
                ).json()
                client_id = clients[0]['id']
                role = admin.get(f'/admin/realms/tracereq/clients/{client_id}/roles/system_admin')
                role.raise_for_status()
                response = admin.post(
                    location + f'/role-mappings/clients/{client_id}', json=[role.json()]
                )
                assert response.status_code == 204
            yield url.rstrip('/'), username, password, request.param
        finally:
            assert admin.delete(location).status_code == 204


def test_real_keycloak_login_authorship_and_logout(migrated_settings, keycloak_account):
    url, username, password, is_admin = keycloak_account
    settings = migrated_settings.model_copy(
        update={
            'keycloak_issuer': url + '/realms/tracereq',
            'keycloak_internal_issuer': None,
            'oidc_client_secret': SecretStr(os.environ['OIDC_CLIENT_SECRET']),
            'redis_url': SecretStr(os.environ['TRACEREQ_TEST_REDIS_URL']),
        }
    )
    upgrade_database(settings)
    app = create_app(settings)
    with (
        TestClient(app) as client,
        Redis.from_url(settings.redis_url.get_secret_value()) as cache,
        httpx.Client(
            timeout=15, trust_env=False, cookies=CookieJar(policy=LocalhostCookiePolicy())
        ) as browser,
    ):

        def localhost_cookie_header(request):
            if request.url.host == 'localhost':
                # httpx copies its cookie jar per request, losing the custom policy.
                cookies = httpx.Cookies(CookieJar(policy=LocalhostCookiePolicy()))
                cookies.update(browser.cookies)
                request.headers.pop('Cookie', None)
                cookies.set_cookie_header(request)

        browser.event_hooks['request'].append(localhost_cookie_header)
        assert client.get('/api/projects').status_code == 401
        redirect = client.get('/auth/login', follow_redirects=False)
        assert redirect.status_code == 302
        login_page = browser.get(redirect.headers['location'])
        assert login_page.status_code == 200
        form = LoginForm()
        form.feed(login_page.text)
        assert form.action is not None
        wrong_password = browser.post(form.action, data={'username': username, 'password': 'wrong'})
        assert wrong_password.status_code in {200, 400}
        assert client.get('/auth/me').status_code == 401
        form = LoginForm()
        form.feed(wrong_password.text)
        assert form.action is not None
        authenticated = browser.post(form.action, data={'username': username, 'password': password})
        assert authenticated.status_code == 302
        callback = urlsplit(authenticated.headers['location'])
        assert callback.path == '/auth/callback'
        response = client.get(callback.path + '?' + callback.query, follow_redirects=False)
        assert response.status_code == 303
        user = client.get('/auth/me').json()
        assert user['username'] == username
        # Require two real refresh exchanges, including reuse of the rotated grant.
        for _ in range(2):
            with app.state.session_factory.begin() as session:
                row = session.query(LoginSessionRow).one()
                assert row.identity_expires_at > datetime(2000, 1, 1)
                cache_key = 'tracereq:oidc:refresh:' + row.token_digest
                assert 0 < cache.ttl(cache_key) <= settings.session_idle_timeout + 1
                session.execute(
                    update(LoginSessionRow).values(identity_expires_at=datetime(2000, 1, 1))
                )
            assert client.get('/auth/me').json() == user
        client.headers['X-CSRF-Token'] = user['csrf_token']
        access = client.get('/api/access').json()
        assert access['is_system_admin'] is is_admin
        if not is_admin:
            assert access['can_create_projects'] is False
            assert client.get('/api/projects').json() == []
            assert (
                client.post('/api/projects', json={'name': 'Forbidden project'}).status_code == 403
            )
            assert client.post('/auth/logout').status_code == 200
            assert not cache.exists(cache_key)
            assert client.get('/api/projects').status_code == 401
            return
        project = client.post('/api/projects', json={'name': 'Authenticated project'}).json()
        prefix = f'/api/projects/{project["id"]}/requirements'
        requirement = client.post(
            prefix,
            json={
                'title': 'Real login',
                'requirement_type': 'Бизнес-требование',
            },
        ).json()
        assert requirement['author_user_id'] == user['id']
        assert requirement['author'] == username
        history = client.get(f'{prefix}/{requirement["id"]}/history').json()
        assert history[0]['changed_by_user_id'] == user['id']
        assert (
            client.put(f'{prefix}/{requirement["id"]}', json={'changed_by': 'forged'}).status_code
            == 422
        )
        token = client.cookies.get('tracereq_session')
        assert client.post('/auth/logout').status_code == 200
        assert not cache.exists(cache_key)
        client.cookies.set('tracereq_session', token)
        assert client.get('/api/projects').status_code == 401
