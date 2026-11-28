"""Транспортный контракт OIDC-перехода; прикладные сценарии получают только личность."""

from typing import Protocol

from starlette.requests import Request
from starlette.responses import Response

from tracereq.domain.identity import ExternalIdentity


class IdentityProvider(Protocol):
    async def begin_login(self, request: Request) -> Response: ...
    async def complete_login(self, request: Request) -> ExternalIdentity: ...
    def logout_url(self) -> str: ...


class LoginRejected(Exception):
    pass


class LoginUnavailable(Exception):
    pass
