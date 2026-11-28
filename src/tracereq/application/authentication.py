"""Создание и завершение локальных сеансов после проверки внешней личности."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from tracereq.application.ports import UnitOfWork
from tracereq.domain.errors import InvalidInput
from tracereq.domain.identity import ExternalIdentity, LoginSession, Principal


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AuthenticationService:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    def login(
        self, identity: ExternalIdentity, max_age: int, previous_token: str | None = None
    ) -> tuple[str, Principal]:
        now = utc_now()
        if identity.expires_at <= now:
            raise InvalidInput('Срок действия подтверждения личности истёк')
        if not (
            0 < len(identity.issuer) <= 2048
            and 0 < len(identity.subject) <= 255
            and 0 < len(identity.username) <= 200
        ):
            raise InvalidInput('Недопустимые атрибуты учётной записи')
        display_name = identity.display_name.strip() if identity.display_name else None
        if display_name is not None and len(display_name) > 300:
            raise InvalidInput('Недопустимая длина имени пользователя')
        user = self._uow.users.save(
            identity.issuer, identity.subject, identity.username, display_name or None
        )
        if previous_token:
            self._uow.login_sessions.delete(token_digest(previous_token))
        self._uow.login_sessions.delete_expired()
        token = secrets.token_urlsafe(32)
        session = LoginSession(
            token_digest(token),
            user.id,
            secrets.token_urlsafe(32),
            min(identity.expires_at, now + timedelta(seconds=max_age)),
            identity.is_system_admin,
        )
        self._uow.login_sessions.add(session)
        self._uow.commit()
        return token, Principal(user, session)

    def current(self, token: str | None) -> Principal | None:
        if not token or len(token) > 128:
            return None
        session = self._uow.login_sessions.get(token_digest(token))
        if session is None or session.expires_at <= utc_now():
            return None
        user = self._uow.users.get(session.user_id)
        return Principal(user, session) if user is not None else None

    def logout(self, token: str) -> None:
        self._uow.login_sessions.delete(token_digest(token))
        self._uow.commit()
