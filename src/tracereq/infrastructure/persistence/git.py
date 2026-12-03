from sqlalchemy import case, delete, select, update
from sqlalchemy.orm import Session

from tracereq.domain.errors import NotFound
from tracereq.domain.git import GitRepositorySettings
from tracereq.infrastructure.persistence.models import GitRepositoryRow


def _settings(row: GitRepositoryRow) -> GitRepositorySettings:
    return GitRepositorySettings(row.id, row.name, row.url, row.username, row.encrypted_token)


class SqlAlchemyGitRepositoryStore:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list(self, project_id: int) -> list[GitRepositorySettings]:
        return [
            _settings(row)
            for row in self._session.scalars(
                select(GitRepositoryRow)
                .where(GitRepositoryRow.project_id == project_id)
                .order_by(GitRepositoryRow.id)
            )
        ]

    def get(self, project_id: int, repository_id: int) -> GitRepositorySettings | None:
        row = self._session.scalar(
            select(GitRepositoryRow).where(
                GitRepositoryRow.project_id == project_id, GitRepositoryRow.id == repository_id
            )
        )
        return _settings(row) if row is not None else None

    def add(
        self, project_id: int, name: str, url: str, username: str, encrypted_token: str | None
    ) -> GitRepositorySettings:
        row = GitRepositoryRow(
            project_id=project_id,
            name=name,
            url=url,
            username=username,
            encrypted_token=encrypted_token,
        )
        self._session.add(row)
        self._session.flush()
        return _settings(row)

    def update(
        self,
        project_id: int,
        repository_id: int,
        name: str,
        url: str,
        username: str,
        encrypted_token: str | None,
        replace_token: bool,
    ) -> GitRepositorySettings:
        # A stored credential must never follow the connection to a different URL.
        token = (
            encrypted_token
            if replace_token
            else case((GitRepositoryRow.url == url, GitRepositoryRow.encrypted_token), else_=None)
        )
        row = self._session.scalars(
            update(GitRepositoryRow)
            .where(GitRepositoryRow.project_id == project_id, GitRepositoryRow.id == repository_id)
            .values(name=name, url=url, username=username, encrypted_token=token)
            .returning(GitRepositoryRow),
            execution_options={'populate_existing': True},
        ).one_or_none()
        if row is None:
            raise NotFound('Репозиторий Git не найден.')
        return _settings(row)

    def delete(self, project_id: int, repository_id: int) -> None:
        deleted = self._session.scalar(
            delete(GitRepositoryRow)
            .where(GitRepositoryRow.project_id == project_id, GitRepositoryRow.id == repository_id)
            .returning(GitRepositoryRow.id)
        )
        if deleted is None:
            raise NotFound('Репозиторий Git не найден.')
