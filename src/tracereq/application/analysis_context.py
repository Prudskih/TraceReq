"""Детерминированный отбор снимков без дополнительного обращения к модели."""

import heapq
import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from math import sqrt

from tracereq.domain.analysis import AnalysisContextScope, AnalysisSource, AnalysisUnavailable
from tracereq.domain.errors import InvalidInput

_STOP_WORDS = frozenset(
    'и или в во на с со от до для по из к ко у о об а но не должен должна должно '
    'должны быть это этот эта эти при как система system '
    'the a an and or to of in is be must shall'.split()
)


def _terms(text: str) -> set[str]:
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

    def select(
        self,
        target: AnalysisSource,
        candidates: Iterable[AnalysisSource],
        linked_ids: frozenset[int] = frozenset(),
        reference: AnalysisSource | None = None,
        reserved_bytes: int = 0,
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
        query = _terms(target.title + ' ' + target.description)
        if reference is not None:
            query |= _terms(reference.title + ' ' + reference.description)
        heap: list[tuple[tuple[bool, float, int, int], AnalysisSource, int]] = []
        eligible = matching = 0
        for source in candidates:
            if source.project_id != target.project_id:
                raise InvalidInput('Кандидат контекста принадлежит другому проекту')
            if source.requirement_id == target.requirement_id:
                continue
            eligible += 1
            title, description = _terms(source.title), _terms(source.description)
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
            entry = (rank, source, size)
            if len(heap) < self._policy.max_requirements:
                heapq.heappush(heap, entry)
            elif rank > heap[0][0]:
                heapq.heapreplace(heap, entry)
        selected = []
        for _, source, size in sorted(heap, key=lambda item: item[0], reverse=True):
            if size <= remaining:
                selected.append(source)
                remaining -= size
        return tuple(selected), AnalysisContextScope(
            eligible,
            matching,
            len(selected),
            self._policy.max_requirements,
            self._policy.max_source_bytes,
        )
