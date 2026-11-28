"""Полная область матрицы и последовательность её строк в одном снимке БД."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MatrixAxis:
    id: int
    title: str
    requirement_type_id: int | None = None
    requirement_type: str = ''
    short_label: str = ''
    color: str = ''


@dataclass(frozen=True, slots=True)
class MatrixLink:
    id: int
    source_requirement_id: int
    target_requirement_id: int
    link_type_id: int | None
    link_type: str
    short_label: str
    is_symmetric: bool


@dataclass(frozen=True, slots=True)
class MatrixSnapshot:
    axes: tuple[MatrixAxis, ...]
    rows: Iterable[tuple[int, Mapping[int, str]]]


@dataclass(frozen=True, slots=True)
class MatrixArea:
    total: int
    row_offset: int
    column_offset: int
    rows: tuple[MatrixAxis, ...]
    columns: tuple[MatrixAxis, ...]
    cells: dict[int, dict[int, str]]
    row_total: int = 0
    column_total: int = 0
    links: tuple[MatrixLink, ...] = ()


@dataclass(frozen=True, slots=True)
class GraphNode:
    id: int
    title: str
    requirement_type_id: int | None
    requirement_type: str
    status: str
