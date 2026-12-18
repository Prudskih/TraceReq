"""Сборка сценариев анализа. Каждый запуск владеет своей сессией в рабочем потоке."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from time import monotonic
from typing import Protocol

from tracereq.application.analysis import AnalysisService
from tracereq.application.analysis_context import AnalysisContextPolicy, ContextPreview
from tracereq.application.analysis_deadline import analysis_deadline
from tracereq.application.analysis_ports import AnalysisContextReader, RequirementAnalyzer
from tracereq.application.authorization import AuthorizationService
from tracereq.application.change_analysis import ChangeAnalysisService
from tracereq.application.change_analysis_jira import JiraChangeContextReader
from tracereq.application.change_analysis_ports import ChangeAnalyzer, ChangeContextReader
from tracereq.application.git_analysis import GitAnalysisContext
from tracereq.application.git_ports import GitProvider
from tracereq.application.jira import JiraService
from tracereq.application.jira_ports import JiraProvider, SecretCipher
from tracereq.application.ports import UnitOfWork
from tracereq.domain.analysis import AnalysisConfiguration, AnalysisInput
from tracereq.domain.change_analysis import ChangeAnalysisInput
from tracereq.domain.identity import Principal
from tracereq.settings import Settings


class ContextReader(AnalysisContextReader, ChangeContextReader, Protocol):
    def preview(self, project_id: int, requirement_id: int, revision_id: int) -> ContextPreview: ...


Fits = Callable[[AnalysisInput | ChangeAnalysisInput], bool]
ContextFactory = Callable[[AnalysisContextPolicy, Fits], ContextReader]
BudgetFactory = Callable[[str], Fits]
AnalysisUowFactory = Callable[[], AbstractContextManager[UnitOfWork]]


@dataclass(frozen=True, slots=True)
class AnalysisScenarios:
    settings: Settings
    uow_factory: AnalysisUowFactory
    context_factory: ContextFactory
    budget_factory: BudgetFactory
    analyzer_factory: Callable[[str], RequirementAnalyzer]
    change_analyzer_factory: Callable[[str], ChangeAnalyzer]
    git_provider: GitProvider
    git_cipher: SecretCipher
    jira_provider: JiraProvider
    jira_cipher: SecretCipher

    def _context(self, config: AnalysisConfiguration) -> tuple[ContextReader, Fits]:
        limit = self.settings.analysis_context_limit
        size = self.settings.analysis_context_max_bytes
        policy = AnalysisContextPolicy(
            min(limit, config.context_limit or limit),
            min(size, config.context_max_bytes or size),
            config.glossary,
        )
        fits = self.budget_factory(config.model)
        return self.context_factory(policy, fits), fits

    def _git(self, uow: UnitOfWork) -> GitAnalysisContext:
        return GitAnalysisContext(
            uow, self.git_provider, self.git_cipher, self.settings.analysis_git_timeout_seconds
        )

    def preview(
        self, config: AnalysisConfiguration, requirement_id: int, revision_id: int
    ) -> ContextPreview:
        with analysis_deadline(monotonic() + self.settings.analysis_timeout_seconds):
            reader, _ = self._context(config)
            return reader.preview(config.project_id, requirement_id, revision_id)

    @contextmanager
    def requirement(
        self, principal: Principal, config: AnalysisConfiguration
    ) -> Iterator[AnalysisService]:
        with self.uow_factory() as uow:
            reader, fits = self._context(config)
            yield AnalysisService(
                uow,
                AuthorizationService(uow, principal),
                reader,
                self.analyzer_factory(config.model),
                self._git(uow),
                fits,
            )

    @contextmanager
    def changes(
        self, principal: Principal, config: AnalysisConfiguration
    ) -> Iterator[ChangeAnalysisService]:
        with self.uow_factory() as uow:
            access = AuthorizationService(uow, principal)
            jira = JiraService(uow, access, self.jira_provider, self.jira_cipher)
            reader, fits = self._context(config)
            yield ChangeAnalysisService(
                uow,
                access,
                reader,
                JiraChangeContextReader(jira, self.settings.analysis_jira_limit),
                # Identical revisions need neither gateway configuration nor a model.
                lambda: self.change_analyzer_factory(config.model),
                fits,
                self._git(uow),
            )
