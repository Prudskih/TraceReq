"""Проверяется настоящий OIDC-адаптер с подписанными JWT и подменённым HTTP-транспортом."""

import base64
import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey
from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import update

from tracereq.application.authentication import token_digest
from tracereq.infrastructure.keycloak import KeycloakIdentityProvider
from tracereq.infrastructure.persistence.models import Base, LoginSessionRow
from tracereq.settings import Settings
from tracereq.web.app import create_app


@pytest.fixture
def oidc_flow(migrated_settings):
    settings = Settings(
        _env_file=None,
        database_url=migrated_settings.database_url,
        oidc_client_secret=migrated_settings.oidc_client_secret,
        oauth_cookie_secret=migrated_settings.oauth_cookie_secret,
        redis_url=os.environ.get('TRACEREQ_TEST_REDIS_URL', 'redis://127.0.0.1:1/0'),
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
        refreshing = form['grant_type'] == ['refresh_token']
        if refreshing:
            assert request.headers['Authorization'].startswith('Basic ')
            context['exchanges'].append(form['refresh_token'][0])
            if 'failure' in context:
                return context['failure']
        else:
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
            **({} if refreshing else {'nonce': context['nonce']}),
        } | context['claims']
        return httpx.Response(
            200,
            json={
                'access_token': 'opaque-access-token',
                'token_type': 'Bearer',
                **context.get('grant', {}),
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
    assert 0 < int(SimpleCookie(cookie)['tracereq_session']['max-age']) <= 300


@pytest.fixture
def renewable(oidc_flow):
    if not os.environ.get('TRACEREQ_TEST_REDIS_URL'):
        pytest.skip('Set TRACEREQ_TEST_REDIS_URL for Redis session tests')
    client, context = oidc_flow
    context.update(grant={'refresh_token': 'first-opaque-grant'}, exchanges=[])
    response = client.get(
        '/auth/callback', params={'code': 'code', 'state': context['state']}, follow_redirects=False
    )
    assert response.status_code == 303
    assert 'first-opaque-grant' not in response.headers['set-cookie']
    cookie = SimpleCookie(response.headers['set-cookie'])
    assert 43100 < int(cookie['tracereq_session']['max-age']) <= 43200
    token = client.cookies.get('tracereq_session')
    key = 'tracereq:oidc:refresh:' + token_digest(token)
    with Redis.from_url(os.environ['TRACEREQ_TEST_REDIS_URL']) as cache:
        try:
            value = cache.get(key)
            assert value and b'first-opaque-grant' not in value and token.encode() not in value
            assert 3590 < cache.ttl(key) <= 3601
            yield client, context, cache, key
        finally:
            cache.delete(key)


def expire(client, field='identity_expires_at'):
    with client.app.state.session_factory.begin() as db:
        db.execute(update(LoginSessionRow).values({field: datetime(2000, 1, 1)}))


def test_activity_extends_redis_ttl_only_up_to_absolute_expiry(renewable):
    client, context, cache, key = renewable
    now = datetime.now(UTC).replace(tzinfo=None)
    hard_limit = now + timedelta(minutes=10)
    with client.app.state.session_factory.begin() as db:
        db.execute(
            update(LoginSessionRow).values(
                idle_expires_at=now + timedelta(minutes=1), expires_at=hard_limit
            )
        )
    cache.expire(key, 60)
    response = client.get('/api/projects')
    assert response.status_code == 200
    assert response.headers['X-Session-Remaining'] == response.headers['X-Session-Absolute']
    assert 590 < cache.ttl(key) <= 601
    assert not context['exchanges']
    expire(client)
    assert client.get('/auth/me').status_code == 200
    assert 590 < cache.ttl(key) <= 601
    with client.app.state.session_factory() as db:
        assert db.query(LoginSessionRow).one().expires_at == hard_limit


def test_tampered_redis_value_cannot_be_sent_to_keycloak(renewable):
    client, context, cache, key = renewable
    cache.set(key, b'not-an-encrypted-token', ex=60)
    expire(client)
    assert client.get('/auth/me').status_code == 401
    assert not cache.exists(key)
    assert not context['exchanges']


def test_refresh_rotates_once_across_parallel_requests_and_rechecks_roles(renewable):
    client, context, cache, key = renewable
    token = client.cookies.get('tracereq_session')
    first = client.get('/auth/me')
    assert 43100 < int(first.headers['X-Session-Absolute']) <= 43200
    original = cache.get(key)
    context['claims'] = {'resource_access': {'tracereq-web': {'roles': ['system_admin']}}}
    context['grant'] = {'refresh_token': 'second-opaque-grant'}
    expire(client)
    assert client.post('/api/projects', json={'name': 'invalid csrf'}).status_code == 403
    assert not context['exchanges']
    with ThreadPoolExecutor(max_workers=6) as pool:
        replies = list(pool.map(lambda _: client.get('/api/access'), range(6)))
    assert all(reply.json()['is_system_admin'] for reply in replies)
    assert context['exchanges'] == ['first-opaque-grant']
    assert cache.get(key) != original and b'second-opaque-grant' not in cache.get(key)
    assert client.get('/auth/me').json() == first.json()
    assert client.cookies.get('tracereq_session') == token
    context.update(claims={}, grant={})
    for _ in range(2):
        expire(client)
        assert client.get('/api/users').status_code == 403
    assert context['exchanges'][1:] == ['second-opaque-grant'] * 2


@pytest.mark.parametrize('field', ['expires_at', 'idle_expires_at'])
def test_refresh_cannot_revive_expired_session(renewable, field):
    client, context, _, _ = renewable
    expire(client)
    expire(client, field)
    assert client.get('/auth/me').status_code == 401
    assert not context['exchanges']


@pytest.mark.parametrize(
    'claims',
    [
        {'sub': 'different-user'},
        {'aud': 'another-client'},
        {'iss': 'https://other.test'},
        {'nonce': 'wrong'},
        {'exp': 1},
    ],
)
def test_invalid_refreshed_identity_revokes_session(renewable, claims):
    client, context, cache, key = renewable
    context['claims'] = claims
    expire(client)
    assert client.get('/auth/me').status_code == 401
    assert not cache.exists(key)
    assert client.get('/auth/me').status_code == 401
    assert len(context['exchanges']) == 1


def test_refresh_without_parsed_claims_revokes_session(renewable, monkeypatch):
    client, context, cache, key = renewable
    provider = client.app.state.identity_provider
    monkeypatch.setattr(provider._client, 'parse_id_token', AsyncMock(return_value=None))
    expire(client)
    assert client.get('/auth/me').status_code == 401
    assert not cache.exists(key)
    assert client.get('/auth/me').status_code == 401
    assert len(context['exchanges']) == 1


def test_temporary_error_preserves_session_but_revocation_ends_it(renewable):
    client, context, cache, key = renewable
    expire(client)
    context['failure'] = httpx.Response(503, text='sensitive')
    response = client.get('/api/projects')
    assert response.status_code == 503 and 'sensitive' not in response.text
    assert cache.exists(key)
    del context['failure']
    assert client.get('/auth/me').status_code == 200
    expire(client)
    context['failure'] = httpx.Response(400, json={'error': 'invalid_grant'})
    assert client.get('/auth/me').status_code == 401
    assert not cache.exists(key)


def test_missing_grant_rejects_refresh_without_contacting_keycloak(renewable):
    client, context, cache, key = renewable
    cache.delete(key)
    expire(client)
    assert client.get('/auth/me').status_code == 401
    assert not context['exchanges']


def test_redis_outage_does_not_block_local_logout(renewable, monkeypatch):
    client, context, _, _ = renewable
    csrf = client.get('/auth/me').json()['csrf_token']
    expire(client)

    def unavailable(*args, **kwargs):
        raise RedisConnectionError('sensitive')

    with monkeypatch.context() as patch:
        patch.setattr(Redis, 'execute_command', unavailable)
        assert client.get('/auth/me').status_code == 503
        assert client.post('/auth/logout', headers={'X-CSRF-Token': csrf}).status_code == 200
    assert not context['exchanges']
    assert client.get('/auth/me').status_code == 401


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
