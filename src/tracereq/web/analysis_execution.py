"""Один ручной запуск в процессе приложения с ограниченным временем ожидания."""

from collections.abc import Callable
from threading import Lock
from time import monotonic
from typing import TypeVar

from anyio import fail_after, to_thread

from tracereq.application.analysis_deadline import analysis_deadline, remaining_analysis_time
from tracereq.domain.analysis import AnalysisTimedOut
from tracereq.domain.errors import Conflict

_T = TypeVar('_T')


class AnalysisExecution:
    def __init__(self) -> None:
        self._lock = Lock()

    async def run(self, operation: Callable[[], _T], timeout: float) -> _T:
        expires_at = monotonic() + timeout

        def work() -> _T:
            if not self._lock.acquire(blocking=False):
                raise Conflict('Анализ уже выполняется')
            try:
                with analysis_deadline(expires_at):
                    remaining_analysis_time()
                    result = operation()
                    remaining_analysis_time()
                    return result
            finally:
                self._lock.release()

        # The worker owns its resources and the lock until cleanup, even if SQL is blocked.
        try:
            with fail_after(timeout):
                return await to_thread.run_sync(work, abandon_on_cancel=True)
        except TimeoutError:
            raise AnalysisTimedOut() from None
