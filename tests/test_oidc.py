"""Проверяется настоящий OIDC-адаптер с подписанными JWT и подменённым HTTP-транспортом."""

import base64
import hashlib
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey

from tracereq.infrastructure.keycloak import KeycloakIdentityProvider
from tracereq.infrastructure.persistence.models import Base
from tracereq.settings import Settings
from tracereq.web.app import create_app


@pytest.fixture
def oidc_flow(migrated_settings):
    settings = Settings(
        _env_file=None,
        database_url=migrated_settings.database_url,
        keycloak_issuer='https://public.identity.test/realms/tracereq',
        keycloak_internal_issuer='http://private.identity.test/realms/tracereq',
    )
    signing_key = RSAKey.generate_key(2048, parameters={'kid': 'test-key'})
    context = {'claims': {}, 'calls': [], 'key': signing_key}

    def handler(request):
        context['calls'].append(str(request.url))
        if request.url.path.endswith('/certs'):
            return httpx.Response(200, json={'keys': [signing_key.as_dict(private=False)]})
        assert (
            str(request.url)
            == 'http://private.identity.test/realms/tracereq/protocol/openid-connect/token'
        )
        form = parse_qs(request.content.decode())
        verifier = form['code_verifier'][0]
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip('=')
        )
        assert challenge == context['challenge']
        assert form['redirect_uri'] == ['http://localhost:5000/auth/callback']
        claims = {
            'iss': settings.keycloak_issuer,
            'sub': 'stable-subject',
            'aud': 'tracereq-web',
            'preferred_username': 'analyst',
            'exp': int(time.time()) + 300,
            'iat': int(time.time()),
            'nonce': context['nonce'],
        } | context['claims']
        return httpx.Response(
            200,
            json={
                'access_token': 'opaque-access-token',
                'token_type': 'Bearer',
                'id_token': jwt.encode({'alg': 'RS256', 'kid': 'test-key'}, claims, context['key']),
            },
        )

    provider = KeycloakIdentityProvider(settings, transport=httpx.MockTransport(handler))
    app = create_app(settings, identity_provider=provider)
    with TestClient(app) as client:
        Base.metadata.create_all(app.state.session_factory.kw['bind'])
        response = client.get('/auth/login', follow_redirects=False)
        query = parse_qs(urlsplit(response.headers['location']).query)
        context['nonce'] = query['nonce'][0]
        context['challenge'] = query['code_challenge'][0]
        context['state'] = query['state'][0]
        yield client, context


def test_valid_signed_id_token_creates_session_without_saving_oidc_tokens(oidc_flow):
    client, context = oidc_flow
    response = client.get(
        '/auth/callback',
        params={'code': 'valid-code', 'state': context['state']},
        follow_redirects=False,
    )
    assert response.status_code == 303
    cookie = response.headers['set-cookie']
    assert 'HttpOnly' in cookie
    assert 'opaque-access-token' not in cookie
    assert client.get('/auth/me').json()['username'] == 'analyst'
    assert client.get('/api/projects').status_code == 200
    assert all('private.identity.test' in url for url in context['calls'])
    assert not client.cookies.get('tracereq_oidc')
    assert 'data-logout' in client.get('/').text


@pytest.mark.parametrize(
    'claims',
    [
        {'iss': 'https://attacker.test'},
        {'aud': 'other-client'},
        {'nonce': 'wrong'},
        {'exp': 1},
        {'sub': ''},
        {'preferred_username': 'x' * 201},
    ],
)
def test_invalid_id_token_claims_cannot_create_session(oidc_flow, claims):
    client, context = oidc_flow
    context['claims'] = claims
    response = client.get('/auth/callback', params={'code': 'code', 'state': context['state']})
    assert response.status_code == 401
    assert client.get('/api/projects').status_code == 401


def test_invalid_signature_cannot_create_session(oidc_flow):
    client, context = oidc_flow
    context['key'] = RSAKey.generate_key(2048, parameters={'kid': 'test-key'})
    response = client.get('/auth/callback', params={'code': 'code', 'state': context['state']})
    assert response.status_code == 401
    assert not client.cookies.get('tracereq_session')


def test_wrong_state_is_rejected_before_code_exchange(oidc_flow):
    client, context = oidc_flow
    response = client.get('/auth/callback?code=valid&state=wrong')
    assert response.status_code == 401
    assert context['calls'] == []


def test_expired_login_flow_is_rejected_before_code_exchange(oidc_flow, monkeypatch):
    client, context = oidc_flow
    now = time.time()
    monkeypatch.setattr('tracereq.infrastructure.keycloak.time', lambda: now + 601)
    response = client.get('/auth/callback', params={'code': 'code', 'state': context['state']})
    assert response.status_code == 401
    assert context['calls'] == []


@pytest.mark.parametrize(
    ('claims', 'is_admin'),
    [
        ({'resource_access': {'tracereq-web': {'roles': ['system_admin']}}}, True),
        ({'resource_access': {'another-client': {'roles': ['system_admin']}}}, False),
        ({'resource_access': {'tracereq-web': {'roles': 'system_admin'}}}, False),
        ({'realm_access': {'roles': ['system_admin', 'admin']}}, False),
        ({'is_system_admin': True}, False),
        ({'preferred_username': 'admin'}, False),
    ],
)
def test_admin_access_only_comes_from_dedicated_role_of_our_client(oidc_flow, claims, is_admin):
    client, context = oidc_flow
    context['claims'] = claims
    response = client.get(
        '/auth/callback', params={'code': 'code', 'state': context['state']}, follow_redirects=False
    )
    assert response.status_code == 303
    assert client.get('/api/access').json()['is_system_admin'] is is_admin
    assert client.get('/api/users').status_code == (200 if is_admin else 403)


@pytest.mark.parametrize(
    ('profile', 'expected'),
    [
        ({'name': '  Анна Петрова  '}, 'Анна Петрова'),
        ({'given_name': 'Анна', 'family_name': 'Петрова'}, 'Анна Петрова'),
        ({'name': ' ', 'given_name': 'Анна'}, 'Анна'),
        ({}, None),
    ],
)
def test_verified_profile_exposes_optional_display_name(oidc_flow, profile, expected):
    client, context = oidc_flow
    context['claims'] = profile
    response = client.get(
        '/auth/callback',
        params={'code': 'valid-code', 'state': context['state']},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert client.get('/auth/me').json()['display_name'] == expected
    if expected:
        assert expected in client.get('/').text


@pytest.mark.parametrize('profile', [{'name': ['invalid']}, {'name': 'x' * 301}])
def test_invalid_profile_does_not_create_session(oidc_flow, profile):
    client, context = oidc_flow
    context['claims'] = profile
    response = client.get(
        '/auth/callback',
        params={'code': 'valid-code', 'state': context['state']},
        follow_redirects=False,
    )
    assert response.status_code == 401
    assert client.get('/auth/me').status_code == 401
