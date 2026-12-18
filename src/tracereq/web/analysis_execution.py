"""Один ручной запуск в процессе приложения с ограниченным временем ожидания."""

import json
import logging
from collections.abc import Callable
from threading import Lock
from time import monotonic
from typing import Literal, TypeVar

from anyio import fail_after, to_thread

from tracereq.application.analysis_deadline import analysis_deadline, remaining_analysis_time
from tracereq.application.analysis_timing import AnalysisTiming
from tracereq.domain.analysis import AnalysisTimedOut
from tracereq.domain.errors import ApplicationError, Conflict
from tracereq.web.errors import application_status

_T = TypeVar('_T')
logger = logging.getLogger(__name__)


class AnalysisExecution:
    def __init__(self) -> None:
        self._lock = Lock()
        self._owner: int | None = None

    async def run(
        self,
        operation: Callable[[], _T],
        timeout: float,
        *,
        project_id: int,
        kind: Literal['requirement', 'changes'],
    ) -> _T:
        timing = AnalysisTiming()
        expires_at = monotonic() + timeout
        blocked_by = None

        def work() -> _T:
            nonlocal blocked_by
            with self._lock:
                if self._owner is not None:
                    blocked_by = 'same_project' if self._owner == project_id else 'other_project'
                    raise Conflict('Анализ уже выполняется')
                self._owner = project_id
            try:
                with analysis_deadline(expires_at), timing.collect():
                    remaining_analysis_time()
                    result = operation()
                    remaining_analysis_time()
                    return result
            finally:
                with self._lock:
                    self._owner = None

        # Only the worker releases the slot, even if HTTP has already timed out.
        status = None
        try:
            with fail_after(timeout):
                result = await to_thread.run_sync(work, abandon_on_cancel=True)
            status = 200
            return result
        except TimeoutError:
            status = 504
            raise AnalysisTimedOut() from None
        except ApplicationError as exc:
            status = application_status(exc)
            raise
        except Exception:
            status = 500
            raise
        finally:
            if status is not None:
                event = {
                    'kind': kind,
                    'status': status,
                    'blocked_by': blocked_by if status == 409 else None,
                    **timing.snapshot(),
                }
                logger.info('analysis_timing %s', json.dumps(event))
