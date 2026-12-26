"""Фабрика приложения — место сборки конкретных зависимостей."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from hashlib import sha256
from pathlib import Path

from anyio import Semaphore, create_task_group
from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import sessionmaker
from starlette.middleware.sessions import SessionMiddleware

from tracereq.application.analysis_pipeline import (
    ReviewedChangeAnalyzer,
    ReviewedRequirementAnalyzer,
)
from tracereq.application.analysis_ports import RequirementAnalyzer
from tracereq.application.change_analysis_ports import ChangeAnalyzer
from tracereq.application.git_ports import GitProvider
from tracereq.application.jira_ports import JiraProvider
from tracereq.application.ports import ReportExporter
from tracereq.domain.analysis import DEFAULT_ANALYSIS_MODEL, AnalysisUnavailable
from tracereq.domain.git import GitUnavailable
from tracereq.infrastructure.documents.xlsx import XlsxExporter
from tracereq.infrastructure.git import GitCliProvider
from tracereq.infrastructure.jira import AtlassianJiraProvider, FernetSecretCipher
from tracereq.infrastructure.keycloak import KeycloakIdentityProvider
from tracereq.infrastructure.opencode_analysis import (
    OpenCodeAnalysisConfig,
    OpenCodeRequirementAnalyzer,
)
from tracereq.infrastructure.opencode_changes import OpenCodeChangeAnalyzer
from tracereq.infrastructure.opencode_prompt import OpenCodeRequestBudget
from tracereq.infrastructure.opencode_transport import OpenCodeTextGenerator
from tracereq.infrastructure.persistence.analysis import SqlAlchemyAnalysisContextReader
from tracereq.infrastructure.persistence.archive_cleanup import clean_expired_archives
from tracereq.infrastructure.persistence.database import (
    MAX_OVERFLOW,
    POOL_SIZE,
    create_database_engine,
)
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.infrastructure.refresh_store import RedisRefreshStore
from tracereq.infrastructure.secrets import FernetIntegrationCipher
from tracereq.settings import Settings
from tracereq.web.analysis_wiring import (
    AnalysisScenarios,
    AnalysisUowFactory,
    BudgetFactory,
    ContextFactory,
    Fits,
)
from tracereq.web.dependencies import get_principal
from tracereq.web.errors import register_error_handlers
from tracereq.web.identity_provider import IdentityProvider
from tracereq.web.routers import (
    access,
    analysis,
    approvals,
    authentication,
    catalogs,
    changes,
    comments,
    documents,
    git,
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
    git_provider: GitProvider | None = None,
    analysis_factory: Callable[[str], RequirementAnalyzer] | None = None,
    change_analysis_factory: Callable[[str], ChangeAnalyzer] | None = None,
    analysis_uow_factory: AnalysisUowFactory | None = None,
    analysis_context_factory: ContextFactory | None = None,
    analysis_budget_factory: BudgetFactory | None = None,
) -> FastAPI:
    config = settings if settings is not None else Settings()

    if not config.oidc_client_secret.get_secret_value().strip():
        raise ValueError('Set OIDC_CLIENT_SECRET before starting TraceReq')
    if not config.oauth_cookie_secret.get_secret_value().strip():
        raise ValueError('Set OAUTH_COOKIE_SECRET before starting TraceReq')

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_database_engine(config)
        session_factory = sessionmaker(bind=engine, expire_on_commit=False)
        app.state.session_factory = session_factory
        app.state.refresh_store = RedisRefreshStore(config.redis_url.get_secret_value())
        app.state.db_request_slots = Semaphore(POOL_SIZE + MAX_OVERFLOW)
        try:
            async with create_task_group() as tasks:
                tasks.start_soon(clean_expired_archives, session_factory)
                try:
                    yield
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            app.state.refresh_store.close()
            engine.dispose()

    app = FastAPI(title='TraceReq', version='2.0.0', lifespan=lifespan)
    app.state.settings = config

    def gateway_config(model: str = DEFAULT_ANALYSIS_MODEL) -> OpenCodeAnalysisConfig:
        if not config.opencode_base_url.strip():
            raise AnalysisUnavailable('Укажите OPENCODE_BASE_URL в .env и перезапустите TraceReq.')
        try:
            return OpenCodeAnalysisConfig(
                base_url=config.opencode_base_url,
                token=config.opencode_token,
                password=config.opencode_password,
                model=model,
                timeout_seconds=config.analysis_timeout_seconds,
                max_input_bytes=config.analysis_request_max_bytes,
                max_preliminary_bytes=config.analysis_preliminary_max_bytes,
            )
        except ValueError:
            raise AnalysisUnavailable(
                'Проверьте OPENCODE_BASE_URL в .env и перезапустите TraceReq.'
            ) from None

    def default_analysis_factory(model: str) -> RequirementAnalyzer:
        gateway = OpenCodeRequirementAnalyzer(gateway_config(model))
        return ReviewedRequirementAnalyzer(gateway, gateway)

    def default_change_analysis_factory(model: str) -> ChangeAnalyzer:
        gateway = OpenCodeChangeAnalyzer(gateway_config(model))
        return ReviewedChangeAnalyzer(gateway, gateway)

    app.state.analysis_factory = analysis_factory or default_analysis_factory
    app.state.change_analysis_factory = change_analysis_factory or default_change_analysis_factory

    def check_analysis_connection(model: str) -> None:
        OpenCodeTextGenerator(gateway_config(model)).check_connection()

    app.state.check_analysis_connection = check_analysis_connection
    app.state.jira_provider = (
        jira_provider if jira_provider is not None else AtlassianJiraProvider(config)
    )
    app.state.jira_cipher = FernetSecretCipher(config.jira_token_key.get_secret_value())
    app.state.git_provider = git_provider if git_provider is not None else GitCliProvider()
    app.state.git_cipher = FernetIntegrationCipher(
        config.git_token_key.get_secret_value(), 'GIT_TOKEN_KEY', 'Git', GitUnavailable
    )

    def request_budget(model: str) -> Fits:
        return OpenCodeRequestBudget(
            'openai',
            model,
            config.analysis_request_max_bytes,
            config.analysis_preliminary_max_bytes,
        ).fits

    def analysis_scenarios() -> AnalysisScenarios:
        state = app.state
        return AnalysisScenarios(
            settings=config,
            uow_factory=analysis_uow_factory
            or partial(SqlAlchemyUnitOfWork, state.session_factory),
            context_factory=analysis_context_factory
            or partial(SqlAlchemyAnalysisContextReader, state.session_factory),
            budget_factory=analysis_budget_factory or request_budget,
            analyzer_factory=state.analysis_factory,
            change_analyzer_factory=state.change_analysis_factory,
            git_provider=state.git_provider,
            git_cipher=state.git_cipher,
            jira_provider=state.jira_provider,
            jira_cipher=state.jira_cipher,
        )

    app.state.analysis_scenarios = analysis_scenarios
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
    async def handle_request(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Release admission when headers are ready, including for slow XLSX downloads.
        async with AsyncExitStack() as stack:
            request.state.before_response = stack
            response = await call_next(request)
        if not request.url.path.startswith('/static/'):
            response.headers['Cache-Control'] = 'no-store'
        if hasattr(request.state, 'session_seconds'):
            response.headers['X-Session-Remaining'] = str(request.state.session_seconds)
            response.headers['X-Session-Absolute'] = str(request.state.absolute_seconds)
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
        git.router,
        analysis.router,
    ):
        api.include_router(router)
    app.include_router(api)
    app.include_router(authentication.router)
    app.include_router(jira.oauth_router)
    app.include_router(pages.router)
    register_error_handlers(app)
    return app
