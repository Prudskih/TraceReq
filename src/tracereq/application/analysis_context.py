"""Детерминированный отбор снимков без дополнительного обращения к модели."""

import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, replace

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.application.revision_matcher import Match, RevisionMatcher, validate_glossary
from tracereq.domain.analysis import AnalysisContextScope, AnalysisSource, AnalysisUnavailable
from tracereq.domain.errors import InvalidInput

_RELOAD_BATCH = 32


@dataclass(frozen=True, slots=True)
class CandidateDecision:
    requirement_id: int
    revision_id: int
    title: str
    reasons: tuple[str, ...]
    excluded_by: str | None


@dataclass(frozen=True, slots=True)
class ContextPreview:
    target: AnalysisSource
    context: tuple[AnalysisSource, ...]
    scope: AnalysisContextScope
    candidates: tuple[CandidateDecision, ...]


@dataclass(frozen=True, slots=True)
class _RankedCandidate:
    requirement_id: int
    revision_id: int
    match: Match
    size: int
    title: str
    # One-shot in-memory iterables have no snapshot from which to reload the text.
    source: AnalysisSource | None

    def resolve(self, project_id: int, batch: dict[int, AnalysisSource]) -> AnalysisSource:
        if self.source is not None:
            return self.source
        source = batch.get(self.revision_id)
        if source is None or (source.project_id, source.requirement_id, source.revision_id) != (
            project_id,
            self.requirement_id,
            self.revision_id,
        ):
            raise InvalidInput('Редакция не соответствует снимку контекста')
        return source

    def sort_key(self) -> tuple[bool, bool, int, float, int, int]:
        return (
            not self.match.linked,
            not self.match.identifier,
            -len(self.match.synonyms),
            -self.match.score,
            self.requirement_id,
            self.revision_id,
        )


def _size(source: AnalysisSource) -> int:
    return len(json.dumps(asdict(source), ensure_ascii=False).encode('utf-8'))


@dataclass(frozen=True, slots=True)
class AnalysisContextPolicy:
    max_requirements: int = 20
    max_source_bytes: int = 100_000
    glossary: tuple[tuple[str, ...], ...] = ()

    def __post_init__(self) -> None:
        if self.max_requirements < 1 or self.max_source_bytes < 1:
            raise ValueError('Пределы контекста должны быть положительными')
        validate_glossary(self.glossary)


class AnalysisContextSelector:
    def __init__(self, policy: AnalysisContextPolicy) -> None:
        self._policy = policy

    def scope(self, eligible: int = 0, matching: int = 0) -> AnalysisContextScope:
        return AnalysisContextScope(
            eligible, matching, 0, self._policy.max_requirements, self._policy.max_source_bytes
        )

    def select(
        self,
        target: AnalysisSource,
        candidates: Iterable[AnalysisSource],
        linked_ids: frozenset[int] = frozenset(),
        reference: AnalysisSource | None = None,
        reserved_bytes: int = 0,
        *,
        decisions: list[CandidateDecision] | None = None,
        fits: Callable[[tuple[AnalysisSource, ...], AnalysisContextScope], bool] | None = None,
        load_sources: Callable[[list[int]], dict[int, AnalysisSource]] | None = None,
    ) -> tuple[tuple[AnalysisSource, ...], AnalysisContextScope]:
        if reserved_bytes < 0:
            raise ValueError('Резерв размера контекста не может быть отрицательным')
        remaining = self._policy.max_source_bytes - _size(target) - reserved_bytes
        if reference is not None:
            if reference.project_id != target.project_id:
                raise InvalidInput('Базовая редакция принадлежит другому проекту')
            remaining -= _size(reference)
        if remaining < 0:
            raise AnalysisUnavailable('Выбранная редакция превышает предел контекста анализа.')
        ranked, scope = self._rank(
            target,
            candidates,
            linked_ids,
            reference,
            remaining,
            preview=decisions is not None,
            keep_sources=load_sources is None,
        )
        if fits is not None and not fits((), scope):
            raise AnalysisUnavailable('Исходные редакции и инструкции превышают бюджет запроса ИИ.')
        selected: tuple[AnalysisSource, ...] = ()
        batch: dict[int, AnalysisSource] = {}
        for index, candidate in enumerate(ranked):
            remaining_analysis_time()
            excluded = None
            if len(selected) == self._policy.max_requirements:
                if decisions is None:
                    break
                excluded = 'source_count'
            elif candidate.size > remaining:
                excluded = 'source_bytes'
            else:
                if load_sources is not None and candidate.revision_id not in batch:
                    # Refill after budget rejections without a query per rejected revision.
                    limit = (
                        _RELOAD_BATCH
                        if batch
                        else min(_RELOAD_BATCH, self._policy.max_requirements)
                    )
                    batch = load_sources(
                        [
                            item.revision_id
                            for item in ranked[index : index + limit]
                            if item.size <= remaining
                        ]
                    )
                    remaining_analysis_time()
                proposed = (*selected, candidate.resolve(target.project_id, batch))
                if fits is not None and not fits(
                    proposed, replace(scope, selected_count=len(proposed))
                ):
                    excluded = 'request_bytes'
                else:
                    selected = proposed
                    remaining -= candidate.size
            if decisions is not None:
                decisions.append(
                    CandidateDecision(
                        candidate.requirement_id,
                        candidate.revision_id,
                        candidate.title,
                        candidate.match.reasons,
                        excluded,
                    )
                )
        return selected, replace(scope, selected_count=len(selected))

    def _rank(
        self,
        target: AnalysisSource,
        candidates: Iterable[AnalysisSource],
        linked_ids: frozenset[int],
        reference: AnalysisSource | None,
        remaining: int,
        *,
        preview: bool,
        keep_sources: bool,
    ) -> tuple[list[_RankedCandidate], AnalysisContextScope]:
        matcher = RevisionMatcher(target, reference, self._policy.glossary)
        ranked: list[_RankedCandidate] = []
        eligible = matching = 0
        for source in candidates:
            remaining_analysis_time()
            if source.project_id != target.project_id:
                raise InvalidInput('Кандидат контекста принадлежит другому проекту')
            if source.requirement_id == target.requirement_id:
                continue
            eligible += 1
            match = matcher.match(source, source.requirement_id in linked_ids)
            if match is None:
                continue
            matching += 1
            size = _size(source)
            if size <= remaining or preview:
                ranked.append(
                    _RankedCandidate(
                        source.requirement_id,
                        source.revision_id,
                        match,
                        size,
                        source.title if preview else '',
                        source if keep_sources else None,
                    )
                )
        ranked.sort(key=_RankedCandidate.sort_key)
        return ranked, self.scope(eligible, matching)
