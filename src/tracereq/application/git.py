from tracereq.application.authorization import AuthorizationService
from tracereq.application.git_ports import GitProvider
from tracereq.application.jira_ports import SecretCipher
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.errors import InvalidInput, NotFound
from tracereq.domain.git import GitBranches, GitRepositorySettings, validate_repository_url


class GitService:
    def __init__(
        self,
        uow: UnitOfWork,
        access: AuthorizationService,
        provider: GitProvider,
        cipher: SecretCipher,
        timeout: float,
    ) -> None:
        self._uow, self._access, self._provider, self._cipher = uow, access, provider, cipher
        self._timeout = timeout

    def _admin(self, project_id: int) -> None:
        self._access.require_admin()
        self._access.require(project_id, Permission.VIEW_PROJECT)

    def list(self, project_id: int, *, admin: bool = False) -> list[GitRepositorySettings]:
        if admin:
            self._admin(project_id)
        else:
            self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        return self._uow.git.list(project_id)

    def save(
        self,
        project_id: int,
        name: str,
        url: str,
        username: str,
        token: str | None,
        *,
        repository_id: int | None = None,
        replace_token: bool = True,
    ) -> GitRepositorySettings:
        self._admin(project_id)
        validate_repository_url(url)
        if ':' in username or any(ord(char) < 32 or ord(char) == 127 for char in username):
            raise InvalidInput('Имя пользователя Git содержит недопустимые символы.')
        try:
            username.encode('utf-8')
            encrypted = self._cipher.encrypt(token) if token else None
        except UnicodeError:
            raise InvalidInput('Учётные данные Git содержат недопустимые символы.') from None
        if repository_id is None:
            result = self._uow.git.add(project_id, name, url, username, encrypted)
        else:
            result = self._uow.git.update(
                project_id, repository_id, name, url, username, encrypted, replace_token
            )
        self._uow.commit()
        return result

    def delete(self, project_id: int, repository_id: int) -> None:
        self._admin(project_id)
        self._uow.git.delete(project_id, repository_id)
        self._uow.commit()

    def branches(self, project_id: int, repository_id: int) -> GitBranches:
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        repository = self._uow.git.get(project_id, repository_id)
        if repository is None:
            raise NotFound('Репозиторий Git не найден.')
        self._uow.rollback()
        token = (
            self._cipher.decrypt(repository.encrypted_token) if repository.encrypted_token else None
        )
        result = self._provider.branches(repository, token, self._timeout)
        self._access.require(project_id, Permission.ANALYZE_REQUIREMENT)
        return result
