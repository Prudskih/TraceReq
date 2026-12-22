"""Хранение локальных пользователей и отзываемых сеансов."""

from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import Insert as PostgreSQLInsert
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import Insert as SQLiteInsert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from tracereq.domain.identity import LoginSession, User
from tracereq.infrastructure.persistence.models import LoginSessionRow, UserRow, utc_now


def user_entity(row: UserRow) -> User:
    return User(row.id, row.issuer, row.subject, row.username, row.display_name)


class SqlAlchemyUserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, user_id: int) -> User | None:
        row = self._session.get(UserRow, user_id)
        return user_entity(row) if row is not None else None

    def list(self) -> list[User]:
        return [
            user_entity(row)
            for row in self._session.scalars(select(UserRow).order_by(UserRow.username, UserRow.id))
        ]

    def find(self, issuer: str, subject: str) -> User | None:
        row = self._find_row(issuer, subject)
        return user_entity(row) if row is not None else None

    def _find_row(self, issuer: str, subject: str) -> UserRow | None:
        return self._session.scalar(
            select(UserRow).where(UserRow.issuer == issuer, UserRow.subject == subject)
        )

    def save(
        self, issuer: str, subject: str, username: str, display_name: str | None = None
    ) -> User:
        # Atomic upsert handles concurrent first logins without committing the user
        # independently from its login session (including SQLite's transaction mode).
        dialect = self._session.get_bind().dialect.name
        statement: PostgreSQLInsert | SQLiteInsert
        if dialect == 'postgresql':
            statement = postgres_insert(UserRow)
        elif dialect == 'sqlite':
            statement = sqlite_insert(UserRow)
        else:
            raise ValueError('User identity storage supports only SQLite and PostgreSQL')
        statement = statement.values(
            issuer=issuer, subject=subject, username=username, display_name=display_name
        )
        upsert = statement.on_conflict_do_update(
            index_elements=['issuer', 'subject'],
            set_={'username': username, 'display_name': display_name},
        ).returning(UserRow)
        row = self._session.scalars(upsert, execution_options={'populate_existing': True}).one()
        return user_entity(row)


class SqlAlchemyLoginSessionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, token_digest: str, *, lock: bool = False) -> LoginSession | None:
        if lock and self._session.get_bind().dialect.name == 'sqlite':
            # SQLite ignores FOR UPDATE. Take its write lock before reading the grant.
            self._session.execute(
                update(LoginSessionRow)
                .where(LoginSessionRow.token_digest == token_digest)
                .values(idle_expires_at=LoginSessionRow.idle_expires_at)
            )
        row = self._session.get(
            LoginSessionRow, token_digest, with_for_update=lock, populate_existing=lock
        )
        if row is None:
            return None
        return LoginSession(
            row.token_digest,
            row.user_id,
            row.csrf_token,
            row.expires_at,
            row.is_system_admin,
            row.identity_expires_at,
            row.idle_expires_at,
        )

    def add(self, session: LoginSession) -> None:
        self._session.add(
            LoginSessionRow(
                token_digest=session.token_digest,
                user_id=session.user_id,
                csrf_token=session.csrf_token,
                expires_at=session.expires_at,
                is_system_admin=session.is_system_admin,
                identity_expires_at=session.identity_expires_at,
                idle_expires_at=session.idle_expires_at,
            )
        )

    def renew(self, session: LoginSession) -> None:
        self._session.execute(
            update(LoginSessionRow)
            .where(LoginSessionRow.token_digest == session.token_digest)
            .values(
                idle_expires_at=session.idle_expires_at,
                identity_expires_at=session.identity_expires_at,
                is_system_admin=session.is_system_admin,
            )
        )

    def delete(self, token_digest: str) -> None:
        self._session.execute(
            delete(LoginSessionRow).where(LoginSessionRow.token_digest == token_digest)
        )

    def delete_expired(self) -> None:
        self._session.execute(
            delete(LoginSessionRow).where(
                or_(
                    LoginSessionRow.expires_at <= utc_now(),
                    LoginSessionRow.idle_expires_at <= utc_now(),
                )
            )
        )
