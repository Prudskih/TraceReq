"""Хранение комментариев: только вставка и чтение."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracereq.domain.comments import CommentPage, RequirementComment
from tracereq.domain.identity import User
from tracereq.infrastructure.persistence.models import RequirementCommentRow


def comment_entity(row: RequirementCommentRow) -> RequirementComment:
    return RequirementComment(
        row.id, row.requirement_id, row.author_user_id, row.author_name, row.text, row.created_at
    )


class SqlAlchemyCommentRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def page(self, requirement_id: int, limit: int, before_id: int | None) -> CommentPage:
        statement = select(RequirementCommentRow).where(
            RequirementCommentRow.requirement_id == requirement_id
        )
        if before_id is not None:
            statement = statement.where(RequirementCommentRow.id < before_id)
        rows = list(
            self._session.scalars(
                statement.order_by(RequirementCommentRow.id.desc()).limit(limit + 1)
            )
        )
        selected = rows[:limit]
        return CommentPage(
            [comment_entity(row) for row in reversed(selected)],
            selected[-1].id if len(rows) > limit else None,
        )

    def add(self, requirement_id: int, author: User, text: str) -> RequirementComment:
        row = RequirementCommentRow(
            requirement_id=requirement_id,
            author_user_id=author.id,
            author_name=author.username,
            text=text,
        )
        self._session.add(row)
        self._session.flush()
        return comment_entity(row)
