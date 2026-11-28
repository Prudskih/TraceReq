"""Фабрика приложения — место сборки конкретных зависимостей."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import sessionmaker
from starlette.middleware.sessions import SessionMiddleware

from tracereq.application.jira_ports import JiraProvider
from tracereq.application.ports import ReportExporter
from tracereq.infrastructure.documents.xlsx import XlsxExporter
from tracereq.infrastructure.jira import AtlassianJiraProvider, FernetSecretCipher
from tracereq.infrastructure.keycloak import KeycloakIdentityProvider
from tracereq.infrastructure.persistence.database import create_database_engine
from tracereq.settings import Settings
from tracereq.web.dependencies import get_principal
from tracereq.web.errors import register_error_handlers
from tracereq.web.identity_provider import IdentityProvider
from tracereq.web.routers import (
    access,
    approvals,
    authentication,
    catalogs,
    changes,
    comments,
    documents,
    jira,
    links,
    pages,
    projects,
    requirements,
)
from tracereq.web.schemas import ErrorOutput


def create_app(
    settings: Settings | None = None,
    *,
    report_exporter: ReportExporter | None = None,
    identity_provider: IdentityProvider | None = None,
    jira_provider: JiraProvider | None = None,
) -> FastAPI:
    config = settings if settings is not None else Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_database_engine(config)
        app.state.session_factory = sessionmaker(bind=engine, expire_on_commit=False)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title='TraceReq', version='0.2.0', lifespan=lifespan)
    app.state.settings = config
    app.state.jira_provider = (
        jira_provider if jira_provider is not None else AtlassianJiraProvider(config)
    )
    app.state.jira_cipher = FernetSecretCipher(config.jira_token_key.get_secret_value())
    app.state.identity_provider = identity_provider or KeycloakIdentityProvider(config)
    app.add_middleware(
        SessionMiddleware,
        secret_key=config.oauth_cookie_secret.get_secret_value(),
        session_cookie='tracereq_oidc',
        max_age=600,
        same_site='lax',
        https_only=config.cookie_secure,
    )

    @app.middleware('http')
    async def private_responses(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        if not request.url.path.startswith('/static/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    app.state.report_exporter = report_exporter if report_exporter is not None else XlsxExporter()
    assets = Path(__file__).resolve().parent
    app.state.templates = Jinja2Templates(directory=assets / 'templates')
    asset_versions = {
        path.relative_to(assets / 'static').as_posix(): sha256(path.read_bytes()).hexdigest()[:12]
        for path in (assets / 'static').rglob('*')
        if path.suffix in {'.js', '.css'}
    }

    def static_url(request: Request, path: str) -> str:
        return str(
            request.url_for('static', path=path).include_query_params(v=asset_versions[path])
        )

    app.state.templates.env.globals['static_url'] = static_url
    app.mount('/static', StaticFiles(directory=assets / 'static'), name='static')
    api = APIRouter(
        prefix='/api',
        dependencies=[Depends(get_principal)],
        responses={code: {'model': ErrorOutput} for code in (400, 401, 403, 404, 409, 422, 500)},
    )
    for router in (
        projects.router,
        requirements.router,
        links.router,
        documents.router,
        access.router,
        comments.router,
        catalogs.router,
        approvals.router,
        approvals.batch_router,
        changes.router,
        jira.router,
    ):
        api.include_router(router)
    app.include_router(api)
    app.include_router(authentication.router)
    app.include_router(jira.oauth_router)
    app.include_router(pages.router)
    register_error_handlers(app)
    return app
