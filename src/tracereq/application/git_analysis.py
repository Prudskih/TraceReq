"""Rank limited code excerpts and keep the source coverage in the report."""

import re
from collections.abc import Callable
from dataclasses import replace
from time import monotonic
from typing import TypeVar

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.application.analysis_timing import analysis_stage
from tracereq.application.git_ports import GitProvider
from tracereq.application.jira_ports import SecretCipher
from tracereq.application.ports import UnitOfWork
from tracereq.application.revision_matcher import analysis_terms
from tracereq.domain.analysis import AnalysisInput
from tracereq.domain.change_analysis import ChangeAnalysisInput
from tracereq.domain.errors import InvalidInput
from tracereq.domain.git import (
    CodeFragment,
    GitAnalysisScope,
    GitContextStatus,
    GitRepositoryScope,
    GitUnavailable,
    valid_branch,
)

_Material = TypeVar('_Material', AnalysisInput, ChangeAnalysisInput)
_MAX_FRAGMENTS = 24
_MAX_FRAGMENT_CHARS = 1200
_WINDOW_RADIUS = 4


def _code_terms(text: str) -> set[str]:
    separated = re.sub(r'([a-zа-яё0-9])([A-ZА-ЯЁ])', r'\1 \2', text)
    return analysis_terms(separated.replace('_', ' ')) | analysis_terms(text)


class GitAnalysisContext:
    def __init__(
        self, uow: UnitOfWork, provider: GitProvider, cipher: SecretCipher, timeout: float
    ) -> None:
        self._uow, self._provider, self._cipher = uow, provider, cipher
        self._timeout = timeout

    def enrich(
        self,
        project_id: int,
        material: _Material,
        branches: dict[int, str | None] | None,
        fits: Callable[[_Material], bool],
    ) -> tuple[_Material, GitAnalysisScope]:
        repositories = self._uow.git.list(project_id)
        self._uow.rollback()
        by_id = {repo.id: repo for repo in repositories}
        if branches is None:
            branches = dict.fromkeys(by_id)
        if not branches.keys() <= by_id.keys() or any(
            branch is not None and not valid_branch(branch) for branch in branches.values()
        ):
            raise InvalidInput('Выберите допустимые ветки репозиториев текущего проекта.')
        if not branches:
            state = GitContextStatus.SKIPPED if repositories else GitContextStatus.NOT_CONNECTED
            return material, GitAnalysisScope(state)

        base_sources = (
            (material.target,)
            if isinstance(material, AnalysisInput)
            else (material.baseline.source, material.proposed.source)
        )
        query = _code_terms(
            ' '.join(f'{source.title} {source.description}' for source in base_sources)
        )

        def path_score(path: str) -> int:
            return len(query & _code_terms(path))

        remaining = remaining_analysis_time()
        deadline = monotonic() + (
            self._timeout if remaining is None else min(self._timeout, remaining * 0.30)
        )
        scopes = []
        ranked = []
        for index, repository_id in enumerate(sorted(branches)):
            repository = by_id[repository_id]
            branch = branches[repository_id]
            timeout = (deadline - monotonic()) / (len(branches) - index)
            try:
                if timeout <= 0:
                    raise GitUnavailable()
                token = (
                    self._cipher.decrypt(repository.encrypted_token)
                    if repository.encrypted_token
                    else None
                )
                with analysis_stage('git'):
                    snapshot = self._provider.snapshot(
                        repository, token, branch, path_score, timeout
                    )
            except GitUnavailable:
                scopes.append(
                    GitRepositoryScope(
                        repository_id, repository.name, branch, GitContextStatus.UNAVAILABLE
                    )
                )
                continue
            candidates = []
            for file in snapshot.files:
                lines = file.text.splitlines()
                if not lines:
                    continue
                hits = [len(query & _code_terms(line)) for line in lines]
                match = max(range(len(lines)), key=hits.__getitem__)
                path_hits = path_score(file.path)
                score = path_hits * 3 + hits[match] * 2 + min(5, sum(hits))
                if score:
                    start = max(0, match - _WINDOW_RADIUS)
                    end = match + _WINDOW_RADIUS + 1
                    excerpt = '\n'.join(line[:300] for line in lines[start:end])[
                        :_MAX_FRAGMENT_CHARS
                    ]
                    if excerpt.strip():
                        candidates.append((-score, repository_id, file.path, excerpt))
            ranked.extend(sorted(candidates)[:6])
            status = GitContextStatus.BUDGET_EXCLUDED if candidates else GitContextStatus.NO_MATCH
            scopes.append(
                GitRepositoryScope(repository_id, repository.name, snapshot.branch, status)
            )

        selected: tuple[CodeFragment, ...] = ()
        counts: dict[int, int] = {}
        for _, repository_id, path, excerpt in sorted(ranked):
            remaining_analysis_time()
            if len(selected) == _MAX_FRAGMENTS:
                break
            candidate = (*selected, CodeFragment(len(selected) + 1, repository_id, path, excerpt))
            if fits(replace(material, code=candidate)):
                selected = candidate
                counts[repository_id] = counts.get(repository_id, 0) + 1
        scopes = [
            replace(scope, status=GitContextStatus.USED, fragment_count=counts[scope.repository_id])
            if scope.repository_id in counts
            else scope
            for scope in scopes
        ]
        states = {scope.status for scope in scopes}
        state = next(
            status
            for status in (
                GitContextStatus.USED,
                GitContextStatus.UNAVAILABLE,
                GitContextStatus.BUDGET_EXCLUDED,
                GitContextStatus.NO_MATCH,
            )
            if status in states
        )
        return replace(material, code=selected), GitAnalysisScope(state, tuple(scopes))
