"""Локальная личность отделена от учётной записи поставщика и проектных ролей."""

from dataclasses import dataclass, field
from datetime import datetime


class LoginRejected(Exception):
    """Подтверждение личности недействительно или отозвано."""


class LoginUnavailable(Exception):
    """Проверку можно повторить после восстановления связи с провайдером."""


@dataclass(frozen=True, slots=True, repr=False)
class RefreshGrant:
    token: str
    nonce: str


@dataclass(frozen=True, slots=True)
class ExternalIdentity:
    issuer: str
    subject: str
    username: str
    expires_at: datetime
    is_system_admin: bool = False
    display_name: str | None = None
    refresh_grant: RefreshGrant | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class User:
    id: int
    issuer: str
    subject: str
    username: str
    display_name: str | None = None


@dataclass(frozen=True, slots=True)
class LoginSession:
    token_digest: str
    user_id: int
    csrf_token: str
    expires_at: datetime
    is_system_admin: bool = False
    identity_expires_at: datetime | None = None
    idle_expires_at: datetime | None = None

    @property
    def deadline(self) -> datetime:
        return min(self.expires_at, self.idle_expires_at or self.expires_at)


@dataclass(frozen=True, slots=True)
class Principal:
    user: User
    session: LoginSession
