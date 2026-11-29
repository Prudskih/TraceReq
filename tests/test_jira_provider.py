"""Контракт Atlassian HTTP, выбор сайта, ротация и безопасные отказы."""

import asyncio
import json
from time import monotonic
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet

from tracereq.application.analysis_deadline import analysis_deadline
from tracereq.application.jira_commands import ConnectJira
from tracereq.domain.analysis import AnalysisTimedOut
from tracereq.domain.jira import JiraUnavailable
from tracereq.infrastructure.jira import AtlassianJiraProvider, FernetSecretCipher
from tracereq.settings import Settings


def provider(handler):
    return AtlassianJiraProvider(
        Settings(_env_file=None, jira_client_id='client-id', jira_client_secret='private-secret'),
        httpx.MockTransport(handler),
    )


@pytest.mark.parametrize('operation', ['issue', 'refresh'])
def test_analysis_deadline_bounds_jira_reads_and_refresh(operation):
    closed = []

    async def handler(request):
        assert 0 < request.extensions['timeout']['read'] <= 0.5
        try:
            await asyncio.sleep(10)
        finally:
            closed.append(request.method)

    jira = provider(handler)
    with analysis_deadline(monotonic() + 0.5), pytest.raises(AnalysisTimedOut):
        if operation == 'issue':
            jira.issue('access', 'cloud', 'SCRUM-1')
        else:
            jira.refresh('refresh')
    assert closed == ['GET' if operation == 'issue' else 'POST']


def test_oauth_and_read_requests_follow_official_contract():
    calls = []
    cloud = '00000000-0000-0000-0000-000000000001'

    def handler(request):
        calls.append(request)
        if request.url.host == 'auth.atlassian.com':
            body = json.loads(request.content)
            assert body['client_id'] == 'client-id' and body['client_secret'] == 'private-secret'
            if body['grant_type'] == 'authorization_code':
                assert body['code'] == 'one-use-code'
                assert body['redirect_uri'] == 'http://localhost:5000/auth/jira/callback'
            else:
                assert body['grant_type'] == 'refresh_token' and body['refresh_token'] == 'refresh'
            return httpx.Response(
                200,
                json={
                    'access_token': 'access',
                    'refresh_token': 'refresh',
                    'expires_in': 3600,
                    'scope': 'read:jira-work read:me',
                },
            )
        assert request.method == 'GET'
        assert request.headers['authorization'] == 'Bearer access'
        if request.url.path == '/me':
            return httpx.Response(200, json={'account_id': 'account-id'})
        if request.url.path.endswith('accessible-resources'):
            return httpx.Response(
                200,
                json=[
                    {
                        'id': cloud,
                        'url': 'https://other.atlassian.net',
                        'scopes': ['read:jira-work'],
                    },
                    {
                        'id': cloud,
                        'url': 'https://tracereq.atlassian.net',
                        'scopes': ['read:jira-work'],
                    },
                ],
            )
        assert request.url.path.startswith('/ex/jira/' + cloud + '/rest/api/3/')
        if '/project/' in request.url.path:
            return httpx.Response(200, json={'id': '100', 'key': 'SCRUM'})
        assert request.url.params['fields'] == 'summary,status,project'
        return httpx.Response(
            200,
            json={
                'id': '1',
                'key': 'SCRUM-1',
                'fields': {'project': {'id': '100'}, 'summary': 'Task', 'status': {'name': 'Done'}},
            },
        )

    client = provider(handler)
    query = parse_qs(urlsplit(client.authorization_url('unguessable-state')).query)
    assert query['state'] == ['unguessable-state']
    assert set(query['scope'][0].split()) == {'read:jira-work', 'read:me', 'offline_access'}
    assert client.exchange('one-use-code').access == 'access'
    assert client.refresh('refresh').refresh == 'refresh'
    assert client.account_id('access') == 'account-id'
    project = client.project('access', 'https://tracereq.atlassian.net', 'SCRUM')
    assert project.project_id == '100'
    assert client.issue('access', project.cloud_id, 'SCRUM-1').status == 'Done'
    assert all(item.url.host in {'api.atlassian.com', 'auth.atlassian.com'} for item in calls)


@pytest.mark.parametrize('status', [302, 400, 401, 403, 404, 429, 500, 503])
def test_remote_failures_do_not_leak_response_or_follow_redirect(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            status,
            text='private-secret access refresh',
            headers={'Location': 'https://evil.example/token'},
        )

    with pytest.raises(JiraUnavailable) as error:
        provider(handler).exchange('one-use-code')
    assert len(calls) == 1
    assert 'private-secret' not in str(error.value)
    assert 'one-use-code' not in str(error.value)


@pytest.mark.parametrize(
    'payload',
    [
        None,
        [],
        {},
        {'access_token': 'a', 'refresh_token': 'b', 'expires_in': 3600, 'scope': 'write:jira-work'},
        {'access_token': 'a', 'expires_in': 3600},
    ],
)
def test_incomplete_tokens_are_refused(payload):
    with pytest.raises(JiraUnavailable):
        provider(lambda request: httpx.Response(200, json=payload)).exchange('code')


def test_timeout_is_controlled_and_site_selection_cannot_be_guessed():
    def timeout(request):
        raise httpx.ReadTimeout('private-secret', request=request)

    with pytest.raises(JiraUnavailable):
        provider(timeout).issue('access', 'cloud', 'SCRUM-1')
    with pytest.raises(JiraUnavailable):
        provider(lambda request: httpx.Response(200, json=[])).project(
            'access', 'https://tracereq.atlassian.net', 'SCRUM'
        )


@pytest.mark.parametrize(
    'url',
    [
        'http://tracereq.atlassian.net',
        'https://localhost',
        'https://tracereq.atlassian.net.evil.example',
        'https://user:password@tracereq.atlassian.net',
        'https://tracereq.atlassian.net:443',
        'https://tracereq.atlassian.net/rest/api/3',
        'https://tracereq.atlassian.net?x=y',
    ],
)
def test_connection_accepts_only_a_jira_cloud_origin(url):
    with pytest.raises(ValueError):
        ConnectJira(site_url=url, project_key='SCRUM')


def test_cipher_requires_persistent_key_and_rejects_wrong_key():
    with pytest.raises(JiraUnavailable):
        FernetSecretCipher('').encrypt('token')
    cipher = FernetSecretCipher(Fernet.generate_key().decode())
    encrypted = cipher.encrypt('private-token')
    assert cipher.decrypt(encrypted) == 'private-token'
    with pytest.raises(JiraUnavailable):
        FernetSecretCipher(Fernet.generate_key().decode()).decrypt(encrypted)
