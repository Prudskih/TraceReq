"""Правила создания связей между требованиями одного проекта."""

from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import CreateLink
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.catalogs import CatalogKind
from tracereq.domain.entities import Link
from tracereq.domain.errors import Conflict, InvalidInput, NotFound


class LinkService:
    def __init__(self, uow: UnitOfWork, access: AuthorizationService) -> None:
        self._uow = uow
        self._access = access

    def create(self, project_id: int, command: CreateLink) -> Link:
        self._access.require(project_id, Permission.MANAGE_LINKS)
        if self._uow.projects.get(project_id) is None:
            raise NotFound('Project not found')
        if command.source_id == command.target_id:
            raise InvalidInput('A requirement cannot link to itself')
        for requirement_id in (command.source_id, command.target_id):
            if self._uow.requirements.get(project_id, requirement_id) is None:
                raise InvalidInput('Both requirements must belong to this project')
        for requirement_id in sorted((command.source_id, command.target_id)):
            self._uow.requirements.lock(project_id, requirement_id)
        entry = (
            self._uow.catalogs.get(project_id, CatalogKind.LINK_TYPE, command.link_type_id)
            if command.link_type_id is not None
            else self._uow.catalogs.find(
                project_id,
                CatalogKind.LINK_TYPE,
                command.link_type.name if command.link_type else '',
            )
        )
        if entry is None or not entry.is_active:
            raise InvalidInput('Тип связи отсутствует в проекте или отключён')
        for existing in self._uow.links.in_rectangle(
            [command.source_id, command.target_id], [command.source_id, command.target_id]
        ):
            if (
                entry.is_symmetric
                or existing.is_symmetric
                or existing.source_requirement_id == command.source_id
            ):
                direction = '↔' if existing.is_symmetric else '→'
                raise Conflict(
                    f'Пара уже занята связью #{existing.id} «{existing.link_type}»: '
                    f'#{existing.source_requirement_id} {direction} #{existing.target_requirement_id}'
                )
        link = self._uow.links.add(command.source_id, command.target_id, entry)
        self._uow.commit()
        return link

    def delete(self, link_id: int) -> None:
        project_id = self._uow.links.project_id(link_id)
        if project_id is None:
            raise NotFound('Link not found')
        self._access.require(project_id, Permission.MANAGE_LINKS)
        link = self._uow.links.get(link_id)
        if link is None:
            raise NotFound('Link not found')
        for requirement_id in sorted((link.source_requirement_id, link.target_requirement_id)):
            self._uow.requirements.lock(project_id, requirement_id, touch_updated_at=False)
        self._uow.links.delete(link_id)
        self._uow.commit()
