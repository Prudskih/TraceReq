"""OIDC Authorization Code + PKCE; токены остаются внутри адаптера."""

from datetime import UTC, datetime
from time import time
from urllib.parse import urlencode

import httpx
from authlib.common.errors import AuthlibBaseError
from authlib.integrations.starlette_client import OAuth
from joserfc.errors import JoseError
from starlette.requests import Request
from starlette.responses import Response

from tracereq.domain.identity import ExternalIdentity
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
            client_secret=settings.oidc_client_secret.get_secret_value(),
            authorize_url=f'{self._issuer}/protocol/openid-connect/auth',
            access_token_url=f'{internal}/protocol/openid-connect/token',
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
                claims_options={'iss': {'essential': True, 'value': self._issuer}},
                leeway=30,
            )
            claims = token['userinfo']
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
                resource_access.get(self._client_id, {})
                if isinstance(resource_access, dict)
                else {}
            )
            roles = client_roles.get('roles', []) if isinstance(client_roles, dict) else []
            is_admin = isinstance(roles, list) and 'system_admin' in roles
            return ExternalIdentity(
                self._issuer,
                subject,
                username,
                datetime.fromtimestamp(claims['exp'], UTC).replace(tzinfo=None),
                is_admin,
                display_name or None,
            )
        except httpx.HTTPError as exc:
            raise LoginUnavailable from exc
        except (AuthlibBaseError, JoseError, KeyError, TypeError, ValueError, OverflowError) as exc:
            raise LoginRejected from exc

    def logout_url(self) -> str:
        params = urlencode(
            {'client_id': self._client_id, 'post_logout_redirect_uri': self._app_url + '/'}
        )
        return f'{self._issuer}/protocol/openid-connect/logout?{params}'
