"""Замеры этапов одного ручного запуска без содержимого запросов и ответов."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import perf_counter
from typing import Literal

from tracereq.domain.analysis import AnalysisTimedOut

Stage = Literal['context', 'git', 'jira', 'analyzer', 'reviewer']
_current: ContextVar['AnalysisTiming | None'] = ContextVar('analysis_timing', default=None)


class AnalysisTiming:
    def __init__(self) -> None:
        self._started = perf_counter()
        self._lock = Lock()
        self._calls: Counter[Stage] = Counter()
        self._seconds: dict[Stage, float] = {}
        self._usage: dict[Stage, dict[str, int | str]] = {}
        self._active: Stage | None = None
        self._since = self._started
        self._timed_out: Stage | None = None

    @contextmanager
    def collect(self) -> Iterator[None]:
        token = _current.set(self)
        try:
            yield
        finally:
            _current.reset(token)

    @contextmanager
    def measure(self, stage: Stage) -> Iterator[None]:
        with self._lock:
            self._calls[stage] += 1
            self._active = stage
            self._since = perf_counter()
        timed_out = False
        try:
            yield
        except (AnalysisTimedOut, TimeoutError):
            timed_out = True
            raise
        finally:
            with self._lock:
                elapsed = perf_counter() - self._since
                self._seconds[stage] = self._seconds.get(stage, 0.0) + elapsed
                self._active = None
                if timed_out:
                    self._timed_out = stage

    def record_usage(self, metrics: dict[str, int | str]) -> None:
        with self._lock:
            if self._active in ('analyzer', 'reviewer'):
                self._usage[self._active] = metrics

    def snapshot(self) -> dict[str, object]:
        # The HTTP deadline may expire while the worker is still inside a provider call.
        with self._lock:
            now = perf_counter()
            seconds = self._seconds.copy()
            if self._active is not None:
                seconds[self._active] = seconds.get(self._active, 0.0) + (now - self._since)
            return {
                'total_ms': round((now - self._started) * 1000, 3),
                'stages_ms': {key: round(value * 1000, 3) for key, value in seconds.items()},
                'calls': dict(self._calls),
                **({'usage': self._usage.copy()} if self._usage else {}),
                'interrupted_stage': self._active or self._timed_out,
            }


def record_generation(
    prompt: str, output: str, request_bytes: int, tokens: tuple[int, int] | None
) -> None:
    timing = _current.get()
    if timing is None:
        return
    # A rough, reproducible fallback for mixed Russian text and JSON.
    incoming, outgoing = tokens or ((len(prompt) + 2) // 3, (len(output) + 2) // 3)
    timing.record_usage(
        {
            'method': 'gateway' if tokens else 'estimated_chars_div_3_ceil',
            'input_tokens': incoming,
            'output_tokens': outgoing,
            'input_bytes': len(prompt.encode('utf-8')),
            'output_bytes': len(output.encode('utf-8')),
            'request_bytes': request_bytes,
        }
    )


@contextmanager
def analysis_stage(stage: Stage) -> Iterator[None]:
    timing = _current.get()
    if timing is None:
        yield
    else:
        with timing.measure(stage):
            yield
