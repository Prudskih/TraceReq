"""Short-lived, encrypted Keycloak grants. Redis alone cannot authenticate a user."""

import base64
import json
from datetime import UTC
from math import ceil

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from redis import Redis, RedisError
from redis.backoff import NoBackoff
from redis.retry import Retry

from tracereq.domain.identity import LoginRejected, LoginSession, LoginUnavailable, RefreshGrant


def _cipher(token: str) -> Fernet:
    # Only the browser holds the random 256-bit session secret. Neither the DB
    # digest nor a Redis backup can reconstruct the per-session encryption key.
    key = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=b'tracereq/oidc/refresh/v1'
    ).derive(token.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def _expires(session: LoginSession) -> int:
    return ceil(session.deadline.replace(tzinfo=UTC).timestamp())


class RedisRefreshStore:
    def __init__(self, url: str) -> None:
        self._client = Redis.from_url(
            url, socket_connect_timeout=2, socket_timeout=2, retry=Retry(NoBackoff(), 0)
        )

    def close(self) -> None:
        self._client.close()

    @staticmethod
    def _key(digest: str) -> str:
        return f'tracereq:oidc:refresh:{digest}'

    def put(self, token: str, grant: RefreshGrant, session: LoginSession) -> None:
        encrypted = _cipher(token).encrypt(json.dumps([grant.token, grant.nonce]).encode())
        try:
            self._client.set(self._key(session.token_digest), encrypted, exat=_expires(session))
        except RedisError:
            raise LoginUnavailable from None

    def get(self, token: str, digest: str) -> RefreshGrant:
        try:
            encrypted = self._client.get(self._key(digest))
            if not isinstance(encrypted, (bytes, str)) or not encrypted:
                raise LoginRejected
            payload = _cipher(token).decrypt(encrypted)
            return RefreshGrant(*json.loads(payload))
        except RedisError:
            raise LoginUnavailable from None
        except (InvalidToken, ValueError, TypeError):
            raise LoginRejected from None

    def touch(self, session: LoginSession) -> None:
        try:
            if not self._client.expireat(self._key(session.token_digest), _expires(session)):
                raise LoginRejected
        except RedisError:
            raise LoginUnavailable from None

    def discard(self, digest: str) -> None:
        try:
            self._client.delete(self._key(digest))
        except RedisError:
            # PostgreSQL has already revoked the session. The key still has a TTL.
            pass
