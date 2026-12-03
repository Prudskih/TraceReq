"""Публикация и просмотр обсуждения с проверкой прав в прикладном слое."""

from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import PublishComment
from tracereq.application.ports import UnitOfWork
from tracereq.domain.access import Permission
from tracereq.domain.comments import CommentPage, RequirementComment
from tracereq.domain.errors import InvalidInput, NotFound


class CommentService:
    def __init__(self, uow: UnitOfWork, access: AuthorizationService) -> None:
        self._uow = uow
        self._access = access

    def _require(self, project_id: int, requirement_id: int, permission: Permission) -> None:
        self._access.require(project_id, permission)
        if self._uow.requirements.get(project_id, requirement_id) is None:
            raise NotFound('Requirement not found')

    def page(
        self, project_id: int, requirement_id: int, limit: int = 50, before_id: int | None = None
    ) -> CommentPage:
        self._require(project_id, requirement_id, Permission.VIEW_PROJECT)
        if not 1 <= limit <= 100 or (before_id is not None and before_id <= 0):
            raise InvalidInput('Недопустимые параметры страницы комментариев')
        return self._uow.comments.page(requirement_id, limit, before_id)

    def publish(
        self, project_id: int, requirement_id: int, command: PublishComment
    ) -> RequirementComment:
        self._access.require(project_id, Permission.COMMENT_REQUIREMENT)
        self._uow.requirements.lock(project_id, requirement_id, touch_updated_at=False)
        comment = self._uow.comments.add(requirement_id, self._access.actor, command.text)
        self._uow.commit()
        return comment
