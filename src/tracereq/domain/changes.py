"""Инварианты изменений действующей редакции, независимые от HTTP и хранилища."""


def permits_direct_confirmation(
    *,
    requirement_creator_role: str,
    requirement_author_user_id: int | None,
    revision_editor_user_id: int | None,
    revision_editor_role: str,
) -> bool:
    """Прямое подтверждение относится к изменению стейкхолдером своего требования.

    Источник и создатель ветки не определяют исполнителя конкретного изменения.
    Неизвестное происхождение старых редакций не даёт исключения из согласования.
    """
    return (
        requirement_creator_role == 'external_stakeholder'
        and requirement_author_user_id is not None
        and revision_editor_user_id == requirement_author_user_id
        and revision_editor_role == 'external_stakeholder'
    )
