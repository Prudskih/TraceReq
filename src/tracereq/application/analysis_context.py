"""Детерминированный отбор снимков без дополнительного обращения к модели."""

import json
import re
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, replace
from math import sqrt

from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.domain.analysis import AnalysisContextScope, AnalysisSource, AnalysisUnavailable
from tracereq.domain.errors import InvalidInput

_STOP_WORDS = frozenset(
    'и или в во на с со от до для по из к ко у о об а но не должен должна должно '
    'должны быть это этот эта эти при как система system '
    'the a an and or to of in is be must shall'.split()
)


def analysis_terms(text: str) -> set[str]:
    return {
        word
        for word in re.findall(r'\w+', text.casefold().replace('ё', 'е'))
        if len(word) > 1 and word not in _STOP_WORDS
    }


def _size(source: AnalysisSource) -> int:
    return len(json.dumps(asdict(source), ensure_ascii=False).encode('utf-8'))


@dataclass(frozen=True, slots=True)
class AnalysisContextPolicy:
    max_requirements: int = 20
    max_source_bytes: int = 100_000

    def __post_init__(self) -> None:
        if self.max_requirements < 1 or self.max_source_bytes < 1:
            raise ValueError('Пределы контекста должны быть положительными')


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
        query = analysis_terms(target.title + ' ' + target.description)
        if reference is not None:
            query |= analysis_terms(reference.title + ' ' + reference.description)
        ranked: list[tuple[tuple[bool, float, int, int], AnalysisSource, int]] = []
        eligible = matching = 0
        for source in candidates:
            remaining_analysis_time()
            if source.project_id != target.project_id:
                raise InvalidInput('Кандидат контекста принадлежит другому проекту')
            if source.requirement_id == target.requirement_id:
                continue
            eligible += 1
            title, description = analysis_terms(source.title), analysis_terms(source.description)
            linked = source.requirement_id in linked_ids
            overlap = 3 * len(query & title) + len(query & description)
            if not linked and not overlap:
                continue
            matching += 1
            size = _size(source)
            if size > remaining:
                continue
            score = overlap / sqrt(max(1, len(title | description)))
            rank = (linked, score, -source.requirement_id, -source.revision_id)
            ranked.append((rank, source, size))
        scope = self.scope(eligible, matching)
        if fits is not None and not fits((), scope):
            raise AnalysisUnavailable('Исходные редакции и инструкции превышают бюджет запроса ИИ.')
        selected: tuple[AnalysisSource, ...] = ()
        for _, source, size in sorted(ranked, key=lambda item: item[0], reverse=True):
            remaining_analysis_time()
            if len(selected) == self._policy.max_requirements:
                break
            if size > remaining:
                continue
            proposed = (*selected, source)
            if fits is not None and not fits(
                proposed, replace(scope, selected_count=len(proposed))
            ):
                continue
            selected = proposed
            remaining -= size
        return selected, replace(scope, selected_count=len(selected))
