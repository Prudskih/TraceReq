"""Детерминированный отбор снимков без дополнительного обращения к модели."""

import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, replace

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.application.revision_matcher import Match, RevisionMatcher, validate_glossary
from tracereq.domain.analysis import AnalysisContextScope, AnalysisSource, AnalysisUnavailable
from tracereq.domain.errors import InvalidInput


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
        matcher = RevisionMatcher(target, reference, self._policy.glossary)
        ranked: list[tuple[AnalysisSource, Match, int]] = []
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
            if size <= remaining or decisions is not None:
                ranked.append((source, match, size))
        scope = self.scope(eligible, matching)
        if fits is not None and not fits((), scope):
            raise AnalysisUnavailable('Исходные редакции и инструкции превышают бюджет запроса ИИ.')
        selected: tuple[AnalysisSource, ...] = ()
        ranked.sort(
            key=lambda row: (
                not row[1].linked,
                not row[1].identifier,
                -len(row[1].synonyms),
                -row[1].score,
                row[0].requirement_id,
                row[0].revision_id,
            )
        )
        for source, match, size in ranked:
            remaining_analysis_time()
            excluded = None
            if len(selected) == self._policy.max_requirements:
                if decisions is None:
                    break
                excluded = 'source_count'
            elif size > remaining:
                excluded = 'source_bytes'
            elif fits is not None and not fits(
                (*selected, source), replace(scope, selected_count=len(selected) + 1)
            ):
                excluded = 'request_bytes'
            else:
                selected = (*selected, source)
                remaining -= size
            if decisions is not None:
                decisions.append(
                    CandidateDecision(
                        source.requirement_id,
                        source.revision_id,
                        source.title,
                        match.reasons,
                        excluded,
                    )
                )
        return selected, replace(scope, selected_count=len(selected))
