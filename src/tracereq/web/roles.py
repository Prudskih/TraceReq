"""Отображаемые названия проектных ролей; коды задаёт доменная модель."""

from tracereq.domain.access import ProjectRole

PROJECT_ROLE_LABELS = {
    ProjectRole.PRODUCT_OWNER: 'Владелец продукта',
    ProjectRole.ANALYST: 'Аналитик',
    ProjectRole.LEAD_ANALYST: 'Главный аналитик',
    ProjectRole.TEAM_MEMBER: 'Прочий участник команды',
    ProjectRole.EXTERNAL_STAKEHOLDER: 'Внешний стейкхолдер',
}
