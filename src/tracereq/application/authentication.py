"""Создание и завершение локальных сеансов после проверки внешней личности."""

import hashlib
import secrets
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from tracereq.application.ports import RefreshStore, UnitOfWork
from tracereq.domain.errors import Forbidden, InvalidInput
from tracereq.domain.identity import (
    ExternalIdentity,
    LoginRejected,
    LoginSession,
    LoginUnavailable,
    Principal,
    RefreshGrant,
)


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class AuthenticationService:
    def __init__(
        self, uow: UnitOfWork, idle_timeout: int = 3600, store: RefreshStore | None = None
    ) -> None:
        self._uow = uow
        self._idle = timedelta(seconds=idle_timeout)
        self._store = store

    def _grants(self) -> RefreshStore:
        if self._store is None:
            raise LoginUnavailable
        return self._store

    @staticmethod
    def _validate(identity: ExternalIdentity, now: datetime) -> None:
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

    def login(
        self, identity: ExternalIdentity, max_age: int, previous_token: str | None = None
    ) -> tuple[str, Principal]:
        now = utc_now()
        self._validate(identity, now)
        display_name = identity.display_name.strip() if identity.display_name else None
        user = self._uow.users.save(
            identity.issuer, identity.subject, identity.username, display_name or None
        )
        if previous_token:
            self._uow.login_sessions.delete(token_digest(previous_token))
        self._uow.login_sessions.delete_expired()
        token = secrets.token_urlsafe(32)
        grant = identity.refresh_grant
        limit = now + timedelta(seconds=max_age)
        session = LoginSession(
            token_digest(token),
            user.id,
            secrets.token_urlsafe(32),
            limit if grant else min(identity.expires_at, limit, now + self._idle),
            identity.is_system_admin,
            identity.expires_at if grant else None,
            now + self._idle if grant else None,
        )
        self._uow.login_sessions.add(session)
        if grant:
            self._grants().put(token, grant, session)
        self._uow.commit()
        if previous_token and self._store:
            self._store.discard(token_digest(previous_token))
        return token, Principal(user, session)

    def current(
        self,
        token: str | None,
        refresh: Callable[[RefreshGrant], ExternalIdentity],
        *,
        csrf: str | None = None,
        logging_out: bool = False,
    ) -> Principal | None:
        if not token or len(token) > 128:
            return None
        sessions = self._uow.login_sessions
        digest = token_digest(token)
        session = sessions.get(digest)
        now = utc_now()
        if session is None or session.deadline <= now:
            return None
        if csrf is not None and not secrets.compare_digest(
            csrf.encode(), session.csrf_token.encode()
        ):
            raise Forbidden('Недействительный CSRF-токен')
        user = self._uow.users.get(session.user_id)
        if user is None:
            return None
        if logging_out or session.identity_expires_at is None:
            return Principal(user, session)
        if self._recently_active(session, now):
            return Principal(user, session)

        # Re-read under a row lock before using a potentially single-use grant.
        # Save the new grant before committing the verified role and expiry. A
        # failed DB commit cannot extend the session or resurrect a deleted row.
        session = sessions.get(digest, lock=True)
        now = utc_now()
        if session is None or session.deadline <= now or session.identity_expires_at is None:
            return None
        if self._recently_active(session, now):
            self._uow.commit()
            return Principal(user, session)
        store = self._grants()
        try:
            if session.identity_expires_at <= now:
                identity = refresh(store.get(token, digest))
                now = utc_now()
                self._validate(identity, now)
                grant = identity.refresh_grant
                if (identity.issuer, identity.subject) != (user.issuer, user.subject):
                    raise LoginRejected
                if not grant or session.deadline <= now:
                    raise LoginRejected
                session = replace(
                    session,
                    identity_expires_at=identity.expires_at,
                    is_system_admin=identity.is_system_admin,
                    idle_expires_at=now + self._idle,
                )
                store.put(token, grant, session)
            else:
                session = replace(session, idle_expires_at=now + self._idle)
                store.touch(session)
        except (InvalidInput, LoginRejected):
            self.logout(token)
            return None
        sessions.renew(session)
        self._uow.commit()
        return Principal(user, session)

    def _recently_active(self, session: LoginSession, now: datetime) -> bool:
        # Coalesce bursts from one page without delaying an identity refresh.
        if not session.identity_expires_at or session.identity_expires_at <= now:
            return False
        if not session.idle_expires_at:
            return False
        last_activity = session.idle_expires_at - self._idle
        return now - last_activity < min(timedelta(seconds=5), self._idle / 10)

    def logout(self, token: str) -> None:
        digest = token_digest(token)
        self._uow.login_sessions.delete(digest)
        self._uow.commit()
        if self._store:
            self._store.discard(digest)
