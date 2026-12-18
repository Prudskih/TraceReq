"""Настройка подключения и трассировка; Jira не управляет жизненным циклом требования."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from time import monotonic
from urllib.parse import quote

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.application.analysis_timing import analysis_stage
from tracereq.application.authorization import AuthorizationService
from tracereq.application.jira_ports import JiraProvider, SecretCipher
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.errors import Conflict, InvalidInput, NotFound
from tracereq.domain.jira import (
    JiraBinding,
    JiraConnection,
    JiraIssueList,
    JiraLinkedIssue,
    JiraState,
    JiraTokens,
    JiraUnavailable,
)


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class JiraService:
    def __init__(
        self,
        uow: UnitOfWork,
        access: AuthorizationService,
        provider: JiraProvider,
        cipher: SecretCipher,
    ) -> None:
        self._uow, self._access, self._provider, self._cipher = uow, access, provider, cipher

    def connection(self, project_id: int) -> JiraConnection | None:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        return self._uow.jira.connection(project_id)

    def start(self, project_id: int, site_url: str, project_key: str, session_digest: str) -> str:
        self._access.require_admin()
        self._access.require(project_id, Permission.VIEW_PROJECT)
        self._cipher.encrypt('configuration-check')
        state = token_urlsafe(32)
        url = self._provider.authorization_url(state)
        self._uow.jira.save_state(
            JiraState(
                sha256(state.encode()).hexdigest(),
                project_id,
                session_digest,
                site_url,
                project_key,
                now() + timedelta(minutes=10),
            )
        )
        self._uow.commit()
        return url

    def complete(
        self, state: str, code: str | None, session_digest: str, denied: bool = False
    ) -> int:
        self._access.require_admin()
        pending = self._uow.jira.consume_state(sha256(state.encode()).hexdigest(), session_digest)
        if pending is None:
            raise InvalidInput(
                'OAuth-запрос истёк, уже использован или относится к другому сеансу.'
            )
        self._uow.commit()  # One use, including denied consent and failed exchanges.
        self._access.require(pending.project_id, Permission.VIEW_PROJECT)
        self._uow.rollback()
        if denied or not code:
            raise InvalidInput('Подключение Jira не разрешено. Начните подключение заново.')
        tokens = self._provider.exchange(code)
        account_id = self._provider.account_id(tokens.access)
        remote = self._provider.project(tokens.access, pending.site_url, pending.project_key)
        current = self._uow.jira.connection(pending.project_id, lock=True)
        if (
            current
            and (current.remote.cloud_id, current.remote.project_id)
            != (remote.cloud_id, remote.project_id)
            and self._uow.jira.has_bindings(pending.project_id)
        ):
            raise Conflict('Сначала удалите привязки задач прежнего проекта Jira.')
        grant = self._uow.jira.save_grant(
            self._provider.client_id, account_id, self._encrypted(tokens)
        )
        self._uow.jira.save_connection(JiraConnection(pending.project_id, grant.id, remote))
        self._uow.commit()
        return pending.project_id

    def _encrypted(self, tokens: JiraTokens) -> JiraTokens:
        return JiraTokens(
            self._cipher.encrypt(tokens.access),
            self._cipher.encrypt(tokens.refresh),
            tokens.expires_at,
        )

    def _token(self, connection: JiraConnection) -> str:
        margin = timedelta(seconds=30)
        try:
            grant = self._uow.jira.grant(connection.grant_id)
            remaining_analysis_time()
            if grant.expires_at > now() + margin:
                return self._cipher.decrypt(grant.access)

            # End the read before taking the SQLite write lock. Another caller
            # may have rotated this shared grant while we waited for the lock.
            self._uow.rollback()
            grant = self._uow.jira.grant(connection.grant_id, lock=True)
            remaining_analysis_time()
            if grant.expires_at <= now() + margin:
                refresh_token = self._cipher.decrypt(grant.refresh)
                with analysis_stage('jira'):
                    tokens = self._provider.refresh(refresh_token)
                self._uow.jira.update_grant(grant.id, self._encrypted(tokens))
                self._uow.commit()  # Persist rotation before any later operation can fail.
                return tokens.access
            return self._cipher.decrypt(grant.access)
        finally:
            self._uow.rollback()

    def _requirement(self, project_id: int, requirement_id: int, permission: Permission) -> None:
        self._access.require(project_id, permission)
        if self._uow.requirements.get(project_id, requirement_id) is None:
            raise NotFound('Требование не найдено')

    def issues(self, project_id: int, requirement_id: int) -> JiraIssueList:
        return self._issues(project_id, requirement_id, None)[0]

    def analysis_issues(
        self, project_id: int, requirement_id: int, limit: int
    ) -> tuple[JiraIssueList, int]:
        return self._issues(project_id, requirement_id, limit)

    def _issues(
        self, project_id: int, requirement_id: int, limit: int | None
    ) -> tuple[JiraIssueList, int]:
        self._requirement(project_id, requirement_id, Permission.VIEW_PROJECT)
        remaining_analysis_time()
        connection = self._uow.jira.connection(project_id)
        if connection is None:
            return JiraIssueList(False, ()), 0
        if limit is None:
            bindings = self._uow.jira.bindings(requirement_id)
            total = len(bindings)
        else:
            bindings, total = self._uow.jira.limited_bindings(requirement_id, limit)
        self._uow.rollback()
        remaining_analysis_time()
        token = None
        if bindings:
            try:
                token = self._token(connection)
            except JiraUnavailable:
                pass
        items = []
        deadline = monotonic() + 10
        for binding in bindings:
            remaining_analysis_time()
            issue = None
            if token is not None and monotonic() < deadline:
                try:
                    with analysis_stage('jira'):
                        candidate = self._provider.issue(
                            token, connection.remote.cloud_id, binding.issue_id
                        )
                    if (
                        candidate.id == binding.issue_id
                        and candidate.project_id == connection.remote.project_id
                    ):
                        issue = candidate
                except JiraUnavailable:
                    pass
            key = issue.key if issue else binding.issue_key
            items.append(
                JiraLinkedIssue(
                    binding.issue_id,
                    key,
                    connection.remote.site_url + '/browse/' + quote(key, safe=''),
                    issue.summary if issue else None,
                    issue.status if issue else None,
                    issue is not None,
                )
            )
        return JiraIssueList(True, tuple(items)), total

    def add(self, project_id: int, requirement_id: int, issue_key: str) -> None:
        self._requirement(project_id, requirement_id, Permission.MANAGE_LINKS)
        connection = self._uow.jira.connection(project_id)
        if connection is None:
            raise InvalidInput('Администратор должен подключить проект Jira.')
        self._uow.rollback()
        issue = self._provider.issue(self._token(connection), connection.remote.cloud_id, issue_key)
        if issue.project_id != connection.remote.project_id:
            raise InvalidInput('Задача относится к другому проекту Jira.')
        self._access.require(project_id, Permission.MANAGE_LINKS)
        self._uow.requirements.lock(project_id, requirement_id, touch_updated_at=False)
        current = self._uow.jira.connection(project_id, lock=True)
        if current != connection:
            raise Conflict('Подключение Jira изменилось. Повторите добавление.')
        self._uow.jira.add_binding(JiraBinding(requirement_id, issue.id, issue.key))
        self._uow.commit()

    def remove(self, project_id: int, requirement_id: int, issue_id: str) -> None:
        self._access.require(project_id, Permission.MANAGE_LINKS)
        self._uow.requirements.lock(project_id, requirement_id, touch_updated_at=False)
        self._uow.jira.delete_binding(requirement_id, issue_id)
        self._uow.commit()
