"""Единый формат ошибок без раскрытия SQL и внутренних исключений клиенту."""

import logging
from collections.abc import Mapping

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from tracereq.domain.analysis import AnalysisResultRejected, AnalysisTimedOut, AnalysisUnavailable
from tracereq.domain.errors import ApplicationError, Conflict, Forbidden, InvalidInput, NotFound
from tracereq.domain.git import GitUnavailable
from tracereq.domain.jira import JiraUnavailable

logger = logging.getLogger(__name__)


def application_status(exc: ApplicationError) -> int:
    if isinstance(exc, AnalysisTimedOut):
        status = 504
    elif isinstance(exc, (GitUnavailable, JiraUnavailable, AnalysisUnavailable)):
        status = 503
    elif isinstance(exc, AnalysisResultRejected):
        status = 502
    elif isinstance(exc, Forbidden):
        status = 403
    elif isinstance(exc, NotFound):
        status = 404
    elif isinstance(exc, Conflict):
        status = 409
    elif isinstance(exc, InvalidInput):
        status = 400
    else:
        status = 500
    return status


def error_response(
    request: Request, status: int, message: str, headers: Mapping[str, str] | None = None
) -> Response:
    path = request.url.path
    if (
        status == 404
        and request.method == 'GET'
        and 'text/html' in request.headers.get('accept', '')
        and path != '/api'
        and not path.startswith(('/api/', '/static/'))
    ):
        return request.app.state.templates.TemplateResponse(
            request=request, name='404.html', status_code=404, headers=headers
        )
    return JSONResponse({'error': message}, status_code=status, headers=headers)


async def application_error(request: Request, exc: ApplicationError) -> Response:
    return error_response(request, application_status(exc), str(exc))


async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    messages = [
        f'{".".join(str(part) for part in error["loc"])}: {error["msg"]}' for error in exc.errors()
    ]
    return JSONResponse({'error': '; '.join(messages)}, status_code=422)


async def http_error(request: Request, exc: HTTPException) -> Response:
    return error_response(request, exc.status_code, str(exc.detail), exc.headers)


async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        'Unhandled error for %s %s',
        request.method,
        request.url.path,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return JSONResponse({'error': 'Internal server error'}, status_code=500)


def register_error_handlers(app: FastAPI) -> None:
    app.exception_handler(ApplicationError)(application_error)
    app.exception_handler(RequestValidationError)(validation_error)
    app.exception_handler(HTTPException)(http_error)
    app.exception_handler(Exception)(unexpected_error)
