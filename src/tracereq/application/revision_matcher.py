"""Lexical matching for revision selection. Original text never changes."""

import re
from collections import defaultdict
from dataclasses import dataclass
from math import sqrt

import snowballstemmer

from tracereq.domain.analysis import AnalysisSource
from tracereq.domain.errors import InvalidInput

_IDENTIFIER = re.compile(r'(?<!\w)(?:#|req[- ]?|тр[- ]?)([1-9]\d{0,17})(?!\w)', re.I)
_WORDS = re.compile(r'\w+')
_STOP_WORDS = frozenset(
    'и или в во на с со от до для по из к ко у о об а но не должен должна должно '
    'должны быть это этот эта эти при как система system '
    'the a an and or to of in is be must shall'.split()
)


def words(text: str) -> list[str]:
    return _WORDS.findall(text.casefold().replace('ё', 'е'))


def analysis_terms(text: str) -> set[str]:
    return {word for word in words(text) if len(word) > 1 and word not in _STOP_WORDS}


def validate_glossary(groups: tuple[tuple[str, ...], ...]) -> None:
    seen: set[tuple[str, ...]] = set()
    for group in groups:
        for term in group:
            tokens = tuple(words(term))
            if not tokens or tokens in seen or any(c in term for c in '=\r\n'):
                raise InvalidInput(
                    'Проверьте глоссарий. Нужны непустые уникальные термины без знака «=».'
                )
            seen.add(tokens)


@dataclass(frozen=True, slots=True)
class Match:
    linked: bool
    identifier: bool
    synonyms: tuple[str, ...]
    title: bool
    description: bool
    score: float

    @property
    def reasons(self) -> tuple[str, ...]:
        labels = (
            ('Связь требований', self.linked),
            ('Ссылка по ID', self.identifier),
            ('Совпадение в названии', self.title),
            ('Совпадение в описании', self.description),
        )
        return tuple(name for name, applies in labels if applies) + tuple(
            f'Глоссарий · {term}' for term in self.synonyms
        )


class RevisionMatcher:
    """A stemmer and its bounded word cache belong to one selection only."""

    def __init__(
        self,
        target: AnalysisSource,
        reference: AnalysisSource | None,
        glossary: tuple[tuple[str, ...], ...],
    ) -> None:
        self._ru = snowballstemmer.stemmer('russian')
        self._en = snowballstemmer.stemmer('english')
        self._cache: dict[str, str] = {}
        self._phrases: dict[str, list[tuple[tuple[str, ...], str]]] = defaultdict(list)
        for group in glossary:
            for term in group:
                phrase = self._tokens(term)
                self._phrases[phrase[0]].append((phrase, group[0]))
        self._id = target.requirement_id
        self._references: set[int] = set()
        self._query: set[str] = set()
        self._groups: set[str] = set()
        for source in (target, reference):
            if source is not None:
                self._references.update(self._ids(source))
                for text in (source.title, source.description):
                    terms, groups = self._features(text)
                    self._query.update(terms)
                    self._groups.update(groups)

    @staticmethod
    def _ids(source: AnalysisSource) -> set[int]:
        return {int(n) for n in _IDENTIFIER.findall(source.title + '\n' + source.description)}

    def _stem(self, word: str) -> str:
        if len(word) < 3 or len(word) > 64 or not word.isalpha():
            return word
        if word not in self._cache:
            if len(self._cache) >= 8192:
                self._cache.clear()
            stemmer = self._en if word.isascii() else self._ru
            self._cache[word] = stemmer.stemWord(word)
        return self._cache[word]

    def _tokens(self, text: str) -> tuple[str, ...]:
        return tuple(self._stem(word) for word in words(text))

    def _features(self, text: str) -> tuple[set[str], set[str]]:
        terms = {self._stem(word) for word in analysis_terms(text)}
        groups: set[str] = set()
        if self._phrases:
            tokens = self._tokens(text)
            for i, token in enumerate(tokens):
                for phrase, group in self._phrases.get(token, ()):
                    if tokens[i : i + len(phrase)] == phrase:
                        groups.add(group)
        return terms, groups

    def match(self, source: AnalysisSource, linked: bool) -> Match | None:
        identifier = source.requirement_id in self._references or self._id in self._ids(source)
        title, first = self._features(source.title)
        description, second = self._features(source.description)
        synonyms = tuple(sorted(self._groups & (first | second)))
        heading = self._query & title
        body = self._query & description
        if not (linked or identifier or synonyms or heading or body):
            return None
        score = (3 * len(heading) + len(body)) / sqrt(max(1, len(title | description)))
        return Match(linked, identifier, synonyms, bool(heading), bool(body), score)
