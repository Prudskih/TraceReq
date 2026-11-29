"""OAuth 3LO и чтение Jira через фиксированные HTTPS-узлы Atlassian."""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode
from uuid import UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.domain.analysis import AnalysisTimedOut
from tracereq.domain.jira import JiraIssue, JiraProject, JiraTokens, JiraUnavailable
from tracereq.settings import Settings


class FernetSecretCipher:
    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode()) if key else None
        except ValueError:
            raise ValueError('Некорректный JIRA_TOKEN_KEY') from None

    def encrypt(self, value: str) -> str:
        if self._fernet is None:
            raise JiraUnavailable('Администратору необходимо настроить JIRA_TOKEN_KEY на сервере.')
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        if self._fernet is None:
            raise JiraUnavailable('Администратору необходимо настроить JIRA_TOKEN_KEY на сервере.')
        try:
            return self._fernet.decrypt(value.encode()).decode()
        except (InvalidToken, UnicodeError):
            raise JiraUnavailable(
                'Не удалось расшифровать подключение Jira. Проверьте ключ сервера.'
            ) from None


class AtlassianJiraProvider:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._transport = transport

    @property
    def client_id(self) -> str:
        return self._settings.jira_client_id

    def _credentials(self) -> dict[str, str]:
        secret = self._settings.jira_client_secret.get_secret_value()
        if not self.client_id or not secret:
            raise JiraUnavailable(
                'Администратору необходимо настроить OAuth-приложение Jira на сервере.'
            )
        return {'client_id': self.client_id, 'client_secret': secret}

    def authorization_url(self, state: str) -> str:
        self._credentials()
        return 'https://auth.atlassian.com/authorize?' + urlencode(
            {
                'audience': 'api.atlassian.com',
                'client_id': self.client_id,
                'scope': 'read:jira-work read:me offline_access',
                'redirect_uri': self._settings.public_app_url.rstrip('/') + '/auth/jira/callback',
                'state': state,
                'response_type': 'code',
                'prompt': 'consent',
            }
        )

    def _request(
        self, method: str, url: str, *, token: str | None = None, body: dict | None = None
    ) -> object:
        headers = {
            'Accept': 'application/json',
            **({'Authorization': 'Bearer ' + token} if token else {}),
        }
        remaining = remaining_analysis_time()
        try:
            if remaining is not None and (
                self._transport is None or isinstance(self._transport, httpx.AsyncBaseTransport)
            ):
                return asyncio.run(
                    self._analysis_request(method, url, headers, body, self._transport)
                )
            timeout = min(5.0, remaining) if remaining is not None else 5.0
            with httpx.Client(
                transport=self._transport,
                timeout=httpx.Timeout(timeout, connect=min(3.0, timeout)),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                response = client.request(method, url, headers=headers, json=body)
                response.raise_for_status()
                return response.json()
        except (httpx.HTTPError, ValueError):
            # Never expose response bodies, token exchange payloads or Authorization headers.
            raise JiraUnavailable() from None

    async def _analysis_request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict | None,
        transport: httpx.AsyncBaseTransport | None,
    ) -> object:
        remaining = remaining_analysis_time()
        assert remaining is not None
        timeout = min(5.0, remaining)
        try:
            async with (
                asyncio.timeout(timeout),
                httpx.AsyncClient(
                    transport=transport,
                    timeout=httpx.Timeout(timeout, connect=min(3.0, timeout)),
                    follow_redirects=False,
                    trust_env=False,
                ) as client,
            ):
                response = await client.request(method, url, headers=headers, json=body)
                response.raise_for_status()
                return response.json()
        except TimeoutError:
            if remaining <= 5.0:
                raise AnalysisTimedOut() from None
            raise JiraUnavailable() from None

    def _tokens(self, body: dict) -> JiraTokens:
        data = self._request(
            'POST', 'https://auth.atlassian.com/oauth/token', body=body | self._credentials()
        )
        try:
            if not isinstance(data, dict):
                raise ValueError()
            access, refresh = data['access_token'], data['refresh_token']
            if not (isinstance(access, str) and access and isinstance(refresh, str) and refresh):
                raise ValueError()
            expires = int(data['expires_in'])
            if not 0 < expires <= 86400 * 365:
                raise ValueError()
            scopes = data.get('scope')
            if scopes is not None:
                if not {'read:jira-work', 'read:me'}.issubset(str(scopes).split()):
                    raise ValueError()
            return JiraTokens(
                access, refresh, datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=expires)
            )
        except (AssertionError, KeyError, TypeError, ValueError):
            raise JiraUnavailable(
                'Jira не выдала необходимые OAuth-токены и разрешения. Повторите подключение.'
            ) from None

    def exchange(self, code: str) -> JiraTokens:
        return self._tokens(
            {
                'grant_type': 'authorization_code',
                'code': code,
                'redirect_uri': self._settings.public_app_url.rstrip('/') + '/auth/jira/callback',
            }
        )

    def refresh(self, refresh_token: str) -> JiraTokens:
        return self._tokens({'grant_type': 'refresh_token', 'refresh_token': refresh_token})

    def account_id(self, access_token: str) -> str:
        data = self._request('GET', 'https://api.atlassian.com/me', token=access_token)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get('account_id'), str)
            or not 0 < len(data['account_id']) <= 300
        ):
            raise JiraUnavailable('Не удалось определить учётную запись Atlassian.')
        return data['account_id']

    def project(self, access_token: str, site_url: str, key: str) -> JiraProject:
        sites = self._request(
            'GET', 'https://api.atlassian.com/oauth/token/accessible-resources', token=access_token
        )
        try:
            if not isinstance(sites, list):
                raise ValueError()
            site = next(
                item
                for item in sites
                if isinstance(item, dict)
                and item.get('url', '').rstrip('/') == site_url
                and 'read:jira-work' in item.get('scopes', [])
            )
            cloud_id = str(UUID(site['id']))
            data = self._request(
                'GET',
                f'https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3/project/{quote(key, safe="")}',
                token=access_token,
            )
            if not (
                isinstance(data, dict)
                and re.fullmatch(r'[0-9]{1,100}', data['id'])
                and re.fullmatch(r'[A-Z][A-Z0-9_]{0,99}', data['key'])
            ):
                raise ValueError()
            return JiraProject(cloud_id, site_url, data['id'], data['key'])
        except (AssertionError, StopIteration, KeyError, TypeError, ValueError, AttributeError):
            raise JiraUnavailable(
                'Проект Jira недоступен либо сайт не выбран при авторизации.'
            ) from None

    def issue(self, access_token: str, cloud_id: str, key_or_id: str) -> JiraIssue:
        data = self._request(
            'GET',
            f'https://api.atlassian.com/ex/jira/{quote(cloud_id, safe="")}/rest/api/3/issue/{quote(key_or_id, safe="")}?fields=summary,status,project',
            token=access_token,
        )
        try:
            if not isinstance(data, dict):
                raise ValueError()
            fields = data['fields']
            issue_id, key, project_id = data['id'], data['key'], fields['project']['id']
            summary, status = fields['summary'], fields['status']['name']
            if not (
                re.fullmatch(r'[0-9]{1,100}', issue_id)
                and re.fullmatch(r'[A-Z][A-Z0-9_]*-[0-9]+', key)
                and len(key) <= 100
            ):
                raise ValueError()
            if not (
                re.fullmatch(r'[0-9]{1,100}', project_id)
                and isinstance(summary, str)
                and isinstance(status, str)
            ):
                raise ValueError()
            return JiraIssue(issue_id, key, project_id, summary, status)
        except (KeyError, TypeError, ValueError):
            raise JiraUnavailable() from None
