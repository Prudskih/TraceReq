"""Переходы OIDC и управление cookie локального сеанса."""

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from tracereq.application.authentication import AuthenticationService, utc_now
from tracereq.domain.errors import InvalidInput
from tracereq.web.dependencies import SESSION_COOKIE, CurrentPrincipal, UowDependency
from tracereq.web.identity_provider import LoginRejected, LoginUnavailable

router = APIRouter(prefix='/auth', tags=['Authentication'])


@router.get('/login')
async def login(request: Request) -> Response:
    return await request.app.state.identity_provider.begin_login(request)


@router.get('/callback', include_in_schema=False)
async def callback(request: Request, uow: UowDependency) -> Response:
    try:
        identity = await request.app.state.identity_provider.complete_login(request)
        token, principal = await run_in_threadpool(
            AuthenticationService(uow).login,
            identity,
            request.app.state.settings.session_max_age,
            request.cookies.get(SESSION_COOKIE),
        )
    except (LoginRejected, InvalidInput):
        request.session.clear()
        return _login_error(request, 'Вход не подтверждён. Попробуйте войти ещё раз.', 401)
    except LoginUnavailable:
        request.session.clear()
        return _login_error(request, 'Сервис входа недоступен. Повторите попытку позже.', 503)
    request.session.clear()
    response = RedirectResponse('/', status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max(0, int((principal.session.expires_at - utc_now()).total_seconds())),
        httponly=True,
        secure=request.app.state.settings.cookie_secure,
        samesite='lax',
    )
    return response


def _login_error(request: Request, message: str, status: int) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        request=request, name='login.html', context={'error': message}, status_code=status
    )


@router.get('/me')
def me(principal: CurrentPrincipal) -> dict[str, str | int | None]:
    return {
        'id': principal.user.id,
        'username': principal.user.username,
        'display_name': principal.user.display_name,
        'csrf_token': principal.session.csrf_token,
    }


@router.post('/logout')
def logout(request: Request, _principal: CurrentPrincipal, uow: UowDependency) -> JSONResponse:
    AuthenticationService(uow).logout(request.cookies[SESSION_COOKIE])
    response = JSONResponse({'redirect_url': request.app.state.identity_provider.logout_url()})
    response.delete_cookie(
        SESSION_COOKIE, secure=request.app.state.settings.cookie_secure, samesite='lax'
    )
    request.session.clear()
    return response
