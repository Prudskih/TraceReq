from collections.abc import Callable
from typing import Protocol

from tracereq.domain.git import GitBranches, GitRepositorySettings, GitSnapshot


class GitRepositoryStore(Protocol):
    def list(self, project_id: int) -> list[GitRepositorySettings]: ...
    def get(self, project_id: int, repository_id: int) -> GitRepositorySettings | None: ...
    def add(
        self, project_id: int, name: str, url: str, username: str, encrypted_token: str | None
    ) -> GitRepositorySettings: ...
    def update(
        self,
        project_id: int,
        repository_id: int,
        name: str,
        url: str,
        username: str,
        encrypted_token: str | None,
        replace_token: bool,
    ) -> GitRepositorySettings: ...
    def delete(self, project_id: int, repository_id: int) -> None: ...


class GitProvider(Protocol):
    def branches(
        self, repository: GitRepositorySettings, token: str | None, timeout: float
    ) -> GitBranches: ...
    def snapshot(
        self,
        repository: GitRepositorySettings,
        token: str | None,
        branch: str | None,
        path_score: Callable[[str], int],
        timeout: float,
    ) -> GitSnapshot: ...
