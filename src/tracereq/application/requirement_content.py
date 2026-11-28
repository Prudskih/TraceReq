"""Сборка полного снимка с проверкой проектных справочников и источников."""

from typing import Any

from tracereq.application.commands import CreateRequirement, UpdateRequirement
from tracereq.application.ports import UnitOfWork
from tracereq.domain.catalogs import CatalogKind
from tracereq.domain.enums import Priority, RequirementStatus, RequirementType
from tracereq.domain.errors import InvalidInput


def build_content(
    uow: UnitOfWork,
    project_id: int,
    command: CreateRequirement | UpdateRequirement,
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    previous = previous or {}
    fields = command.model_dump(exclude_unset=True)
    content = dict(previous)
    content['title'] = fields.get('title', previous.get('title', ''))
    content['description'] = fields.get('description', previous.get('description', ''))
    defaults = {
        'requirement_type': RequirementType.FUNCTIONAL,
        'priority': Priority.MEDIUM,
        'status': RequirementStatus.DRAFT,
    }
    for field, default in defaults.items():
        kind = CatalogKind(field)
        entry_id = fields.get(field + '_id', previous.get(field + '_id'))
        if field in fields or entry_id is None:
            value = fields.get(field) or default
            entry = uow.catalogs.find(project_id, kind, value.name)
        else:
            entry = uow.catalogs.get(project_id, kind, entry_id)
        if entry is None:
            raise InvalidInput(f'Значение справочника {field} не найдено в проекте')
        if not entry.is_active and previous.get(field + '_id') != entry.id:
            raise InvalidInput('Отключённое значение нельзя выбрать заново')
        content[field + '_id'] = entry.id
        content[field] = entry.name
        content[field + '_code'] = entry.code
    if 'source_user_ids' in fields or not previous:
        selected = command.source_user_ids or frozenset()
        old = {item['user_id']: item for item in previous.get('sources', [])}
        members = {
            member.user.id: member.user for member in uow.memberships.list_members(project_id)
        }
        if selected - members.keys() - old.keys():
            raise InvalidInput('Источником может быть только участник проекта')
        content['sources'] = [
            old[user_id]
            if user_id in old
            else {'user_id': user_id, 'username': members[user_id].username}
            for user_id in sorted(selected)
        ]
        content['legacy_source'] = ''
    return content


def projection(content: dict[str, Any]) -> dict[str, Any]:
    fields = {name: content.get(name, '') for name in ('title', 'description')}
    for name, enum, default in (
        ('requirement_type', RequirementType, RequirementType.FUNCTIONAL),
        ('priority', Priority, Priority.MEDIUM),
        ('status', RequirementStatus, RequirementStatus.DRAFT),
    ):
        fields[name] = enum.__members__.get(content.get(name + '_code', ''), default)
        fields[name + '_id'] = content[name + '_id']
    fields['source_participants'] = content.get('sources', [])
    fields['source'] = content.get('legacy_source', '')
    return fields
