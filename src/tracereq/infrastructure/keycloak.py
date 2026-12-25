"""OIDC Authorization Code + PKCE и обновление подтверждения личности."""

from collections.abc import Mapping
from datetime import UTC, datetime
from time import time
from urllib.parse import urlencode

import httpx
from authlib.common.errors import AuthlibBaseError
from authlib.integrations.starlette_client import OAuth
from authlib.oauth2.claims import ClaimsOption
from joserfc.errors import JoseError
from starlette.requests import Request
from starlette.responses import Response

from tracereq.domain.identity import ExternalIdentity, RefreshGrant
from tracereq.settings import Settings
from tracereq.web.identity_provider import LoginRejected, LoginUnavailable


class KeycloakIdentityProvider:
    def __init__(
        self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._issuer = settings.keycloak_issuer.rstrip('/')
        self._app_url = settings.public_app_url.rstrip('/')
        self._client_id = settings.oidc_client_id
        internal = (settings.keycloak_internal_issuer or self._issuer).rstrip('/')
        self._token_url = f'{internal}/protocol/openid-connect/token'
        self._secret = settings.oidc_client_secret.get_secret_value()
        self._transport = transport
        self._claims_options: dict[str, ClaimsOption] = {
            'iss': {'essential': True, 'value': self._issuer},
            'aud': {'essential': True, 'value': self._client_id},
        }
        oauth = OAuth()
        client_kwargs = {
            'scope': 'openid profile',
            'code_challenge_method': 'S256',
            'timeout': 10,
            'trust_env': False,
        }
        if transport is not None:
            client_kwargs['transport'] = transport
        self._client = oauth.register(
            'keycloak',
            client_id=self._client_id,
            client_secret=self._secret,
            authorize_url=f'{self._issuer}/protocol/openid-connect/auth',
            access_token_url=self._token_url,
            issuer=self._issuer,
            jwks_uri=f'{internal}/protocol/openid-connect/certs',
            id_token_signing_alg_values_supported=['RS256'],
            client_kwargs=client_kwargs,
        )

    async def begin_login(self, request: Request) -> Response:
        request.session.clear()
        request.session['oidc_started_at'] = time()
        return await self._client.authorize_redirect(request, f'{self._app_url}/auth/callback')

    async def complete_login(self, request: Request) -> ExternalIdentity:
        try:
            started_at = request.session.get('oidc_started_at')
            if not isinstance(started_at, (int, float)) or not 0 <= time() - started_at < 600:
                raise LoginRejected
            token = await self._client.authorize_access_token(
                request,
                claims_options=self._claims_options,
                leeway=30,
            )
            claims = token['userinfo']
            grant = None
            if 'refresh_token' in token:
                grant = self._grant(token['refresh_token'], claims['nonce'])
            return self._identity(claims, grant)
        except httpx.HTTPError as exc:
            raise LoginUnavailable from exc
        except (
            AuthlibBaseError,
            JoseError,
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
            OSError,
        ) as exc:
            raise LoginRejected from exc

    @staticmethod
    def _grant(token: object, nonce: str) -> RefreshGrant:
        if not isinstance(token, str) or not token.strip():
            raise LoginRejected
        return RefreshGrant(token, nonce)

    async def refresh(self, grant: RefreshGrant) -> ExternalIdentity:
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=10, trust_env=False, follow_redirects=False
            ) as client:
                response = await client.post(
                    self._token_url,
                    auth=(self._client_id, self._secret),
                    data={'grant_type': 'refresh_token', 'refresh_token': grant.token},
                )
            if response.status_code == 400:
                error = response.json()
                if isinstance(error, dict) and error.get('error') == 'invalid_grant':
                    raise LoginRejected
            response.raise_for_status()
            token = response.json()
            if not isinstance(token, dict) or not all(
                isinstance(token.get(name), str) and token[name]
                for name in ('access_token', 'id_token')
            ):
                raise LoginRejected
            # OIDC Core §12.2 permits omitting nonce on refresh. If returned, it must match.
            claims = await self._client.parse_id_token(
                token, nonce=None, claims_options=self._claims_options, leeway=30
            )
            if claims is None or claims.get('nonce', grant.nonce) != grant.nonce:
                raise LoginRejected
            rotated = self._grant(token.get('refresh_token', grant.token), grant.nonce)
            return self._identity(claims, rotated)
        except httpx.HTTPError as exc:
            raise LoginUnavailable from exc
        except (
            AuthlibBaseError,
            JoseError,
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
            OSError,
        ) as exc:
            raise LoginRejected from exc

    def _identity(self, claims: Mapping, grant: RefreshGrant | None) -> ExternalIdentity:
        subject = claims['sub']
        username = claims.get('preferred_username') or subject
        if not isinstance(subject, str) or not isinstance(username, str):
            raise LoginRejected
        profile = [claims.get(key) for key in ('name', 'given_name', 'family_name')]
        if any(value is not None and not isinstance(value, str) for value in profile):
            raise LoginRejected
        display_name = str(profile[0] or '').strip() or ' '.join(
            value.strip() for value in profile[1:] if isinstance(value, str) and value.strip()
        )
        resource_access = claims.get('resource_access', {})
        client_roles = (
            resource_access.get(self._client_id, {}) if isinstance(resource_access, dict) else {}
        )
        roles = client_roles.get('roles', []) if isinstance(client_roles, dict) else []
        return ExternalIdentity(
            self._issuer,
            subject,
            username,
            datetime.fromtimestamp(claims['exp'], UTC).replace(tzinfo=None),
            isinstance(roles, list) and 'system_admin' in roles,
            display_name or None,
            grant,
        )

    def logout_url(self) -> str:
        params = urlencode(
            {'client_id': self._client_id, 'post_logout_redirect_uri': self._app_url + '/'}
        )
        return f'{self._issuer}/protocol/openid-connect/logout?{params}'
