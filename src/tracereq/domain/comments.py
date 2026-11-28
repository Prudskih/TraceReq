"""Опубликованные комментарии неизменяемы, имя автора сохраняется снимком."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class RequirementComment:
    id: int
    requirement_id: int
    author_user_id: int
    author_name: str
    text: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class CommentPage:
    items: list[RequirementComment]
    next_before_id: int | None
