"""Связывание HTTP-запроса с прикладными сервисами и адаптерами."""

from collections.abc import Iterator
from secrets import compare_digest
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from tracereq.application.approvals import ApprovalService
from tracereq.application.authentication import AuthenticationService
from tracereq.application.authorization import AuthorizationService
from tracereq.application.catalogs import CatalogService
from tracereq.application.changes import ChangeService
from tracereq.application.comments import CommentService
from tracereq.application.escalations import EscalationService
from tracereq.application.links import LinkService
from tracereq.application.memberships import MembershipService
from tracereq.application.ports import UnitOfWork
from tracereq.application.projects import ProjectService
from tracereq.application.reporting import ReportService
from tracereq.application.requirements import RequirementService
from tracereq.domain.identity import Principal
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.web.analysis_wiring import AnalysisScenarios


async def reserve_db_request(request: Request) -> None:
    # Wait without occupying threads needed by requests that already hold connections.
    await request.state.before_response.enter_async_context(request.app.state.db_request_slots)


def get_uow(
    request: Request, _slot: Annotated[None, Depends(reserve_db_request)]
) -> Iterator[UnitOfWork]:
    with SqlAlchemyUnitOfWork(request.app.state.session_factory) as uow:
        yield uow


UowDependency = Annotated[UnitOfWork, Depends(get_uow)]

SESSION_COOKIE = 'tracereq_session'


def get_optional_principal(request: Request, uow: UowDependency) -> Principal | None:
    return AuthenticationService(uow).current(request.cookies.get(SESSION_COOKIE))


OptionalPrincipal = Annotated[Principal | None, Depends(get_optional_principal)]


def get_principal(request: Request, principal: OptionalPrincipal) -> Principal:
    if principal is None:
        if not request.url.path.startswith(('/api/', '/auth/')):
            raise HTTPException(303, headers={'Location': '/'})
        raise HTTPException(401, 'Требуется вход в систему')
    if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
        csrf_token = request.headers.get('X-CSRF-Token', '')
        if not compare_digest(csrf_token.encode(), principal.session.csrf_token.encode()):
            raise HTTPException(403, 'Недействительный CSRF-токен')
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def get_authorization(uow: UowDependency, principal: CurrentPrincipal) -> AuthorizationService:
    return AuthorizationService(uow, principal)


Authorization = Annotated[AuthorizationService, Depends(get_authorization)]


def get_analysis_scenarios(request: Request) -> AnalysisScenarios:
    return request.app.state.analysis_scenarios()


AnalysisDependency = Annotated[AnalysisScenarios, Depends(get_analysis_scenarios)]


def get_approvals(uow: UowDependency, access: Authorization) -> ApprovalService:
    return ApprovalService(uow, access)


Approvals = Annotated[ApprovalService, Depends(get_approvals)]


def get_changes(uow: UowDependency, access: Authorization) -> ChangeService:
    return ChangeService(uow, access)


def get_escalations(uow: UowDependency, access: Authorization) -> EscalationService:
    return EscalationService(uow, access)


Changes = Annotated[ChangeService, Depends(get_changes)]
Escalations = Annotated[EscalationService, Depends(get_escalations)]


def get_comments(uow: UowDependency, access: Authorization) -> CommentService:
    return CommentService(uow, access)


Comments = Annotated[CommentService, Depends(get_comments)]


def get_catalogs(uow: UowDependency, access: Authorization) -> CatalogService:
    return CatalogService(uow, access)


Catalogs = Annotated[CatalogService, Depends(get_catalogs)]


def get_memberships(uow: UowDependency, access: Authorization) -> MembershipService:
    return MembershipService(uow, access)


Members = Annotated[MembershipService, Depends(get_memberships)]


def get_projects(uow: UowDependency, access: Authorization) -> ProjectService:
    return ProjectService(uow, access)


def get_requirements(uow: UowDependency, access: Authorization) -> RequirementService:
    return RequirementService(uow, access)


def get_links(uow: UowDependency, access: Authorization) -> LinkService:
    return LinkService(uow, access)


def get_reports(request: Request, uow: UowDependency, access: Authorization) -> ReportService:
    return ReportService(uow, request.app.state.report_exporter, access)


Projects = Annotated[ProjectService, Depends(get_projects)]
Requirements = Annotated[RequirementService, Depends(get_requirements)]
Links = Annotated[LinkService, Depends(get_links)]
Reports = Annotated[ReportService, Depends(get_reports)]
