"""Контекст ИИ: выбранная редакция и только действующие редакции того же проекта."""

import json
from collections.abc import Callable, Generator
from dataclasses import asdict, replace
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased, sessionmaker

from tracereq.application.analysis_context import (
    AnalysisContextPolicy,
    AnalysisContextSelector,
    CandidateDecision,
    ContextPreview,
)
from tracereq.application.analysis_deadline import remaining_analysis_time
from tracereq.domain.analysis import (
    AnalysisContextScope,
    AnalysisInput,
    AnalysisSource,
    RequirementFacts,
)
from tracereq.domain.change_analysis import ChangeAnalysisInput, ChangeRevision
from tracereq.domain.errors import InvalidInput, NotFound
from tracereq.infrastructure.persistence.models import (
    JiraBindingRow,
    LinkRow,
    RequirementRevisionRow,
    RequirementRow,
)
from tracereq.infrastructure.persistence.read_session import read_session


def _source(
    project_id: int, requirement_id: int, revision_id: int, content: dict[str, Any]
) -> AnalysisSource:
    title = content.get('title')
    description = content.get('description')
    if description is None:
        description = ''
    if not isinstance(title, str) or not isinstance(description, str):
        raise InvalidInput('Редакция не содержит текст для анализа')
    return AnalysisSource(project_id, requirement_id, revision_id, title, description)


def _change_revision(project_id: int, row: RequirementRevisionRow) -> ChangeRevision:
    content = row.content
    values = [
        '' if content.get(name) is None else content[name]
        for name in ('requirement_type', 'priority', 'status', 'legacy_source')
    ]
    if any(not isinstance(value, str) for value in values):
        raise InvalidInput('Редакция содержит некорректные атрибуты')
    entry_ids = [content.get(name + '_id') for name in ('requirement_type', 'priority', 'status')]
    if any(value is not None and (type(value) is not int or value < 1) for value in entry_ids):
        raise InvalidInput('Редакция содержит некорректные идентификаторы справочников')
    sources = content.get('sources', [])
    if not isinstance(sources, list) or any(
        not isinstance(item, dict) or type(item.get('user_id')) is not int for item in sources
    ):
        raise InvalidInput('Редакция содержит некорректных участников-источников')
    return ChangeRevision(
        _source(project_id, row.requirement_id, row.id, content),
        values[0],
        values[1],
        values[2],
        tuple(sorted({item['user_id'] for item in sources})),
        values[3],
        entry_ids[0],
        entry_ids[1],
        entry_ids[2],
    )


def _attribute_bytes(snapshot: ChangeRevision) -> int:
    full = json.dumps(asdict(snapshot), ensure_ascii=False).encode('utf-8')
    text = json.dumps(asdict(snapshot.source), ensure_ascii=False).encode('utf-8')
    return len(full) - len(text)


class SqlAlchemyAnalysisContextReader:
    def __init__(
        self,
        factory: sessionmaker[Session],
        policy: AnalysisContextPolicy | None = None,
        fits: Callable[[AnalysisInput | ChangeAnalysisInput], bool] | None = None,
    ) -> None:
        self._factory = factory
        self._selector = AnalysisContextSelector(policy or AnalysisContextPolicy())
        self._fits = fits

    def load(self, project_id: int, requirement_id: int, revision_id: int) -> AnalysisInput:
        return self._load(project_id, requirement_id, revision_id, None)

    def preview(self, project_id: int, requirement_id: int, revision_id: int) -> ContextPreview:
        decisions: list[CandidateDecision] = []
        request = self._load(project_id, requirement_id, revision_id, decisions)
        assert request.context_scope is not None
        return ContextPreview(
            request.target, request.context, request.context_scope, tuple(decisions)
        )

    def _load(
        self,
        project_id: int,
        requirement_id: int,
        revision_id: int,
        decisions: list[CandidateDecision] | None,
    ) -> AnalysisInput:
        with read_session(self._factory) as session:
            revision = self._revision(session, project_id, requirement_id, revision_id)
            target = _source(project_id, requirement_id, revision_id, revision.content)
            linked_ids = self._linked_ids(session, project_id, requirement_id)
            has_jira = session.scalar(
                select(
                    select(JiraBindingRow.requirement_id)
                    .where(JiraBindingRow.requirement_id == requirement_id)
                    .exists()
                )
            )
            material = AnalysisInput(
                target,
                (),
                RequirementFacts(
                    has_identifier=True,
                    has_priority=bool(revision.content.get('priority_id'))
                    or bool(revision.content.get('priority')),
                    has_requirement_links=bool(linked_ids),
                    has_jira_links=bool(has_jira),
                ),
            )
            context, scope = self._select(
                session, target, linked_ids, material, decisions=decisions
            )
            return replace(material, context=context, context_scope=scope)

    def load_changes(
        self, project_id: int, requirement_id: int, revision_id: int
    ) -> ChangeAnalysisInput:
        with read_session(self._factory) as session:
            revision = self._revision(session, project_id, requirement_id, revision_id)
            requirement = session.get(RequirementRow, requirement_id)
            assert requirement is not None
            if requirement.active_revision_id is None:
                raise InvalidInput('Нет действующей редакции для сравнения')
            if requirement.active_revision_id == revision_id:
                raise InvalidInput('Выберите редакцию, отличную от действующей')
            active = session.scalar(
                select(RequirementRevisionRow).where(
                    RequirementRevisionRow.id == requirement.active_revision_id,
                    RequirementRevisionRow.requirement_id == requirement_id,
                )
            )
            if active is None:
                raise InvalidInput('Действующая редакция не найдена')
            baseline = _change_revision(project_id, active)
            proposed = _change_revision(project_id, revision)
            material = ChangeAnalysisInput(baseline, proposed, (), self._selector.scope())
            if not material.changed_fields:
                return material
            linked_ids = self._linked_ids(session, project_id, requirement_id)
            context, scope = self._select(
                session,
                proposed.source,
                linked_ids,
                material,
                baseline.source,
                _attribute_bytes(baseline) + _attribute_bytes(proposed),
            )
            return replace(material, context=context, context_scope=scope)

    @staticmethod
    def _revision(
        session: Session, project_id: int, requirement_id: int, revision_id: int
    ) -> RequirementRevisionRow:
        remaining_analysis_time()
        revision = session.scalar(
            select(RequirementRevisionRow)
            .join(RequirementRow, RequirementRow.id == RequirementRevisionRow.requirement_id)
            .where(
                RequirementRow.project_id == project_id,
                RequirementRow.id == requirement_id,
                RequirementRow.archived_at.is_(None),
                RequirementRevisionRow.id == revision_id,
            )
        )
        if revision is None:
            raise NotFound('Редакция требования не найдена')
        return revision

    @staticmethod
    def _linked_ids(session: Session, project_id: int, requirement_id: int) -> frozenset[int]:
        remaining_analysis_time()
        source_req = aliased(RequirementRow)
        target_req = aliased(RequirementRow)
        links = session.execute(
            select(LinkRow.source_requirement_id, LinkRow.target_requirement_id)
            .join(source_req, source_req.id == LinkRow.source_requirement_id)
            .join(target_req, target_req.id == LinkRow.target_requirement_id)
            .where(
                source_req.project_id == project_id,
                target_req.project_id == project_id,
                source_req.archived_at.is_(None),
                target_req.archived_at.is_(None),
                or_(
                    LinkRow.source_requirement_id == requirement_id,
                    LinkRow.target_requirement_id == requirement_id,
                ),
            )
        ).all()
        return frozenset(
            related_id for link in links for related_id in link if related_id != requirement_id
        )

    def _select(
        self,
        session: Session,
        target: AnalysisSource,
        linked_ids: frozenset[int],
        material: AnalysisInput | ChangeAnalysisInput,
        reference: AnalysisSource | None = None,
        reserved_bytes: int = 0,
        decisions: list[CandidateDecision] | None = None,
    ) -> tuple[tuple[AnalysisSource, ...], AnalysisContextScope]:
        def fits(context: tuple[AnalysisSource, ...], scope: AnalysisContextScope) -> bool:
            return self._fits is None or self._fits(
                replace(material, context=context, context_scope=scope)
            )

        # Both passes use the same read snapshot and publication pointers.
        revision = RequirementRevisionRow
        active = (
            select(revision.requirement_id, revision.id, revision.content)
            .join(
                RequirementRow,
                (RequirementRow.active_revision_id == revision.id)
                & (RequirementRow.id == revision.requirement_id),
            )
            .where(
                RequirementRow.project_id == target.project_id,
                RequirementRow.id != target.requirement_id,
                RequirementRow.archived_at.is_(None),
            )
        )

        def candidates() -> Generator[AnalysisSource, None, None]:
            remaining_analysis_time()
            rows = session.execute(
                active.order_by(RequirementRow.id).execution_options(yield_per=100)
            )
            try:
                for requirement_id, revision_id, content in rows:
                    yield _source(target.project_id, requirement_id, revision_id, content)
            finally:
                rows.close()

        def load_sources(ids: list[int]) -> dict[int, AnalysisSource]:
            remaining_analysis_time()
            return {
                revision_id: _source(target.project_id, requirement_id, revision_id, content)
                for requirement_id, revision_id, content in session.execute(
                    active.where(revision.id.in_(ids))
                )
            }

        rows = candidates()
        try:
            return self._selector.select(
                target,
                rows,
                linked_ids,
                reference,
                reserved_bytes,
                decisions=decisions,
                fits=fits if self._fits is not None else None,
                load_sources=load_sources,
            )
        finally:
            rows.close()
