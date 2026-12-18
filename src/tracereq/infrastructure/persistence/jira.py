"""Только хранение и сериализация ротации токенов; внешние вызовы здесь отсутствуют."""

from sqlalchemy import Select, delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from tracereq.domain.jira import (
    JiraBinding,
    JiraConnection,
    JiraGrant,
    JiraProject,
    JiraState,
    JiraTokens,
    JiraUnavailable,
)
from tracereq.infrastructure.persistence.models import (
    JiraBindingRow,
    JiraConnectionRow,
    JiraGrantRow,
    JiraOAuthStateRow,
    RequirementRow,
    utc_now,
)


def grant_entity(row: JiraGrantRow) -> JiraGrant:
    return JiraGrant(row.id, row.access, row.refresh, row.expires_at)


class SqlAlchemyJiraRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def connection(self, project_id: int, lock: bool = False) -> JiraConnection | None:
        if lock:
            self._session.execute(
                update(JiraConnectionRow)
                .where(JiraConnectionRow.project_id == project_id)
                .values(version=JiraConnectionRow.version + 1)
            )
        row = self._session.get(JiraConnectionRow, project_id, populate_existing=True)
        return (
            JiraConnection(
                row.project_id,
                row.grant_id,
                JiraProject(
                    row.cloud_id, row.site_url, row.remote_project_id, row.remote_project_key
                ),
            )
            if row
            else None
        )

    def save_connection(self, connection: JiraConnection) -> None:
        row = self._session.get(JiraConnectionRow, connection.project_id)
        previous_grant_id = row.grant_id if row is not None else None
        if row is None:
            row = JiraConnectionRow(project_id=connection.project_id)
            self._session.add(row)
        row.grant_id = connection.grant_id
        row.cloud_id = connection.remote.cloud_id
        row.site_url = connection.remote.site_url
        row.remote_project_id = connection.remote.project_id
        row.remote_project_key = connection.remote.project_key
        self._session.flush()
        if previous_grant_id is not None and previous_grant_id != connection.grant_id:
            self._session.execute(
                delete(JiraGrantRow).where(
                    JiraGrantRow.id == previous_grant_id,
                    ~exists().where(JiraConnectionRow.grant_id == JiraGrantRow.id),
                )
            )

    def save_state(self, state: JiraState) -> None:
        self._session.execute(
            delete(JiraOAuthStateRow).where(JiraOAuthStateRow.expires_at <= utc_now())
        )
        self._session.add(
            JiraOAuthStateRow(
                digest=state.digest,
                project_id=state.project_id,
                session_digest=state.session_digest,
                site_url=state.site_url,
                project_key=state.project_key,
                expires_at=state.expires_at,
            )
        )
        self._session.flush()

    def consume_state(self, digest: str, session_digest: str) -> JiraState | None:
        row = self._session.scalars(
            delete(JiraOAuthStateRow)
            .where(
                JiraOAuthStateRow.digest == digest,
                JiraOAuthStateRow.session_digest == session_digest,
                JiraOAuthStateRow.expires_at > utc_now(),
            )
            .returning(JiraOAuthStateRow)
        ).one_or_none()
        return (
            JiraState(
                row.digest,
                row.project_id,
                row.session_digest,
                row.site_url,
                row.project_key,
                row.expires_at,
            )
            if row
            else None
        )

    def save_grant(self, client_id: str, account_id: str, tokens: JiraTokens) -> JiraGrant:
        insert = (
            pg_insert if self._session.get_bind().dialect.name == 'postgresql' else sqlite_insert
        )
        values = {
            'access': tokens.access,
            'refresh': tokens.refresh,
            'expires_at': tokens.expires_at,
        }
        query = insert(JiraGrantRow).values(client_id=client_id, account_id=account_id, **values)
        row = self._session.scalars(
            query.on_conflict_do_update(
                index_elements=['client_id', 'account_id'], set_=values
            ).returning(JiraGrantRow),
            execution_options={'populate_existing': True},
        ).one()
        return grant_entity(row)

    def grant(self, grant_id: int, *, lock: bool = False) -> JiraGrant:
        if lock:
            row = self._session.scalars(
                update(JiraGrantRow)
                .where(JiraGrantRow.id == grant_id)
                .values(version=JiraGrantRow.version + 1)
                .returning(JiraGrantRow),
                execution_options={'populate_existing': True},
            ).one_or_none()
        else:
            row = self._session.get(JiraGrantRow, grant_id, populate_existing=True)
        if row is None:
            raise JiraUnavailable('Подключение Jira удалено. Обновите карточку.')
        return grant_entity(row)

    def update_grant(self, grant_id: int, tokens: JiraTokens) -> None:
        self._session.execute(
            update(JiraGrantRow)
            .where(JiraGrantRow.id == grant_id)
            .values(access=tokens.access, refresh=tokens.refresh, expires_at=tokens.expires_at)
        )

    @staticmethod
    def _bindings_query(requirement_id: int) -> Select[tuple[str, str]]:
        return (
            select(JiraBindingRow.issue_id, JiraBindingRow.issue_key)
            .where(JiraBindingRow.requirement_id == requirement_id)
            .order_by(JiraBindingRow.issue_key, JiraBindingRow.issue_id)
        )

    def bindings(self, requirement_id: int) -> list[JiraBinding]:
        rows = self._session.execute(self._bindings_query(requirement_id))
        return [JiraBinding(requirement_id, issue_id, key) for issue_id, key in rows]

    def limited_bindings(self, requirement_id: int, limit: int) -> tuple[list[JiraBinding], int]:
        if limit < 0:
            raise ValueError('Лимит привязок Jira не может быть отрицательным')
        if limit == 0:
            count = select(func.count()).where(JiraBindingRow.requirement_id == requirement_id)
            return [], self._session.execute(count).scalar_one()

        # The window counts all matches before LIMIT, in the same statement snapshot.
        query = self._bindings_query(requirement_id).add_columns(func.count().over()).limit(limit)
        rows = self._session.execute(query).all()
        bindings = [JiraBinding(requirement_id, issue_id, key) for issue_id, key, _ in rows]
        return bindings, rows[0][2] if rows else 0

    def add_binding(self, binding: JiraBinding) -> None:
        self._session.add(
            JiraBindingRow(
                requirement_id=binding.requirement_id,
                issue_id=binding.issue_id,
                issue_key=binding.issue_key,
            )
        )
        self._session.flush()

    def delete_binding(self, requirement_id: int, issue_id: str) -> None:
        self._session.execute(
            delete(JiraBindingRow).where(
                JiraBindingRow.requirement_id == requirement_id, JiraBindingRow.issue_id == issue_id
            )
        )

    def has_bindings(self, project_id: int) -> bool:
        return bool(
            self._session.scalar(
                select(
                    exists().where(
                        JiraBindingRow.requirement_id == RequirementRow.id,
                        RequirementRow.project_id == project_id,
                    )
                )
            )
        )

    def delete_for_project(self, project_id: int) -> None:
        connection = self.connection(project_id, lock=True)
        self._session.execute(
            delete(JiraOAuthStateRow).where(JiraOAuthStateRow.project_id == project_id)
        )
        self._session.execute(
            delete(JiraConnectionRow).where(JiraConnectionRow.project_id == project_id)
        )
        if connection:
            self._session.execute(
                delete(JiraGrantRow).where(
                    JiraGrantRow.id == connection.grant_id,
                    ~exists().where(JiraConnectionRow.grant_id == JiraGrantRow.id),
                )
            )
