"""Локальная личность отделена от учётной записи поставщика и проектных ролей."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ExternalIdentity:
    issuer: str
    subject: str
    username: str
    expires_at: datetime
    is_system_admin: bool = False
    display_name: str | None = None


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


@dataclass(frozen=True, slots=True)
class Principal:
    user: User
    session: LoginSession
