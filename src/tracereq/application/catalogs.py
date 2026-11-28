from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import CreateCatalogEntry, UpdateCatalogEntry
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.catalogs import CatalogEntry, CatalogKind
from tracereq.domain.errors import Conflict, InvalidInput, NotFound


class CatalogService:
    def __init__(self, uow: UnitOfWork, access: AuthorizationService) -> None:
        self._uow = uow
        self._access = access

    def entries(self, project_id: int, kind: CatalogKind) -> list[CatalogEntry]:
        self._access.require(project_id, Permission.VIEW_PROJECT)
        return self._uow.catalogs.entries(project_id, kind)

    def create(
        self, project_id: int, kind: CatalogKind, command: CreateCatalogEntry
    ) -> CatalogEntry:
        self._access.require(project_id, Permission.MANAGE_CATALOGS)
        self._validate_appearance(project_id, kind, command.model_dump(exclude_none=True))
        result = self._uow.catalogs.add(
            project_id, kind, command.name, command.short_label, command.color
        )
        self._uow.commit()
        return result

    def update(
        self, project_id: int, kind: CatalogKind, entry_id: int, command: UpdateCatalogEntry
    ) -> CatalogEntry:
        self._access.require(project_id, Permission.MANAGE_CATALOGS)
        if self._uow.catalogs.get(project_id, kind, entry_id) is None:
            raise NotFound('Catalog entry not found')
        fields = command.model_dump(exclude_unset=True)
        self._validate_appearance(project_id, kind, fields, entry_id)
        result = self._uow.catalogs.update(kind, entry_id, fields)
        self._uow.commit()
        return result

    def _validate_appearance(
        self, project_id: int, kind: CatalogKind, fields: dict, entry_id: int | None = None
    ) -> None:
        if fields.get('color') is not None and kind != CatalogKind.REQUIREMENT_TYPE:
            raise InvalidInput('Цвет задаётся только типу требования')
        label = fields.get('short_label')
        if label is None:
            return
        if kind not in {CatalogKind.REQUIREMENT_TYPE, CatalogKind.LINK_TYPE}:
            raise InvalidInput('Обозначение задаётся только типу требования или связи')
        if kind == CatalogKind.LINK_TYPE:
            if len(label) > 3:
                raise InvalidInput('Обозначение типа связи должно содержать до трёх символов')
            if any(
                item.id != entry_id and item.short_label == label
                for item in self._uow.catalogs.entries(project_id, kind)
            ):
                raise Conflict('Обозначение уже занято типом связи, включая отключённые типы')
