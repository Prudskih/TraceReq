"""Проектные справочники с устойчивыми кодами и изменяемыми названиями."""

from dataclasses import dataclass
from enum import StrEnum

from tracereq.domain.enums import LinkType, Priority, RequirementStatus, RequirementType


class CatalogKind(StrEnum):
    REQUIREMENT_TYPE = 'requirement_type'
    PRIORITY = 'priority'
    STATUS = 'status'
    LINK_TYPE = 'link_type'


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    id: int
    project_id: int
    kind: CatalogKind
    code: str
    name: str
    is_active: bool
    is_symmetric: bool = False
    short_label: str | None = None
    color: str | None = None


TYPE_APPEARANCE = {
    'BUSINESS': ('БТ', '#7752a0'),
    'USER': ('ПТ', '#2468a0'),
    'FUNCTIONAL': ('ФТ', '#187a76'),
    'NON_FUNCTIONAL': ('НФТ', '#92620d'),
    'INTERFACE': ('ИТ', '#a4497e'),
}
LINK_LABELS = {'IMPLEMENTS': 'Р', 'DEPENDS_ON': 'З', 'CONTRADICTS': 'П'}


def available_label(name: str, used: set[str]) -> str:
    candidate = ''.join(word[0] for word in name.split() if word)[:3].upper()
    if candidate and candidate not in used:
        return candidate
    alphabet = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    for number in range(1, 36**3):
        parts = ''
        while number:
            number, digit = divmod(number, 36)
            parts = alphabet[digit] + parts
        if parts not in used:
            return parts
    raise ValueError('Нет свободного короткого обозначения')


INITIAL_CATALOGS = {
    CatalogKind.REQUIREMENT_TYPE: tuple((item.name, item.value) for item in RequirementType),
    CatalogKind.PRIORITY: tuple((item.name, item.value) for item in Priority),
    CatalogKind.STATUS: tuple((item.name, item.value) for item in RequirementStatus),
    CatalogKind.LINK_TYPE: tuple((item.name, item.value) for item in LinkType),
}
