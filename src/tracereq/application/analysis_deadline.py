"""Единый дедлайн ручного анализа для работы в потоке и внешних вызовов."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from tracereq.domain.analysis import AnalysisTimedOut

_deadline: ContextVar[float | None] = ContextVar('analysis_deadline', default=None)


@contextmanager
def analysis_deadline(expires_at: float) -> Iterator[None]:
    token = _deadline.set(expires_at)
    try:
        yield
    finally:
        _deadline.reset(token)


def remaining_analysis_time() -> float | None:
    expires_at = _deadline.get()
    if expires_at is None:
        return None
    remaining = expires_at - monotonic()
    if remaining <= 0:
        raise AnalysisTimedOut()
    return remaining
