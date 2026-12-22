"""Транспортный контракт OIDC-перехода; прикладные сценарии получают только личность."""

from typing import Protocol

from starlette.requests import Request
from starlette.responses import Response

from tracereq.domain.identity import ExternalIdentity, RefreshGrant
from tracereq.domain.identity import LoginRejected as LoginRejected
from tracereq.domain.identity import LoginUnavailable as LoginUnavailable


class IdentityProvider(Protocol):
    async def begin_login(self, request: Request) -> Response: ...
    async def complete_login(self, request: Request) -> ExternalIdentity: ...
    async def refresh(self, grant: RefreshGrant) -> ExternalIdentity: ...
    def logout_url(self) -> str: ...
