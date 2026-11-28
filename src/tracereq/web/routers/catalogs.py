from fastapi import APIRouter

from tracereq.application.commands import CreateCatalogEntry, UpdateCatalogEntry
from tracereq.domain.catalogs import CatalogEntry, CatalogKind
from tracereq.web.dependencies import Catalogs, Requirements

router = APIRouter(prefix='/projects/{project_id}', tags=['Catalogs'])


@router.get('/catalogs/{kind}')
def entries(project_id: int, kind: CatalogKind, service: Catalogs) -> list[CatalogEntry]:
    return service.entries(project_id, kind)


@router.post('/catalogs/{kind}', status_code=201)
def create(
    project_id: int, kind: CatalogKind, command: CreateCatalogEntry, service: Catalogs
) -> CatalogEntry:
    return service.create(project_id, kind, command)


@router.put('/catalogs/{kind}/{entry_id}')
def update(
    project_id: int,
    kind: CatalogKind,
    entry_id: int,
    command: UpdateCatalogEntry,
    service: Catalogs,
) -> CatalogEntry:
    return service.update(project_id, kind, entry_id, command)


@router.get('/source-candidates')
def sources(project_id: int, service: Requirements) -> list[dict[str, int | str]]:
    return service.source_candidates(project_id)


@router.get('/creation-roles')
def creation_roles(project_id: int, service: Requirements) -> list[str]:
    return service.creation_roles(project_id)
