"""Контекст ИИ: выбранная редакция и только действующие редакции того же проекта."""

import json
from dataclasses import asdict
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, aliased, sessionmaker

from tracereq.application.analysis_context import AnalysisContextPolicy, AnalysisContextSelector
from tracereq.domain.analysis import AnalysisInput, AnalysisSource, RequirementFacts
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
        self, factory: sessionmaker[Session], policy: AnalysisContextPolicy | None = None
    ) -> None:
        self._factory = factory
        self._selector = AnalysisContextSelector(policy or AnalysisContextPolicy())

    def load(self, project_id: int, requirement_id: int, revision_id: int) -> AnalysisInput:
        return self._read(project_id, requirement_id, revision_id, False)[0]

    def load_changes(
        self, project_id: int, requirement_id: int, revision_id: int
    ) -> ChangeAnalysisInput:
        material, baseline, proposed = self._read(project_id, requirement_id, revision_id, True)
        assert baseline is not None and proposed is not None and material.context_scope is not None
        return ChangeAnalysisInput(baseline, proposed, material.context, material.context_scope)

    def _read(
        self, project_id: int, requirement_id: int, revision_id: int, with_baseline: bool
    ) -> tuple[AnalysisInput, ChangeRevision | None, ChangeRevision | None]:
        with read_session(self._factory) as session:
            revision = session.scalar(
                select(RequirementRevisionRow)
                .join(RequirementRow, RequirementRow.id == RequirementRevisionRow.requirement_id)
                .where(
                    RequirementRow.project_id == project_id,
                    RequirementRow.id == requirement_id,
                    RequirementRevisionRow.id == revision_id,
                )
            )
            if revision is None:
                raise NotFound('Редакция требования не найдена')
            target = _source(project_id, requirement_id, revision_id, revision.content)
            baseline = proposed = None
            if with_baseline:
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
                baseline, proposed = (
                    _change_revision(project_id, active),
                    _change_revision(project_id, revision),
                )
            # The publication pointer, not a user-defined status label, determines
            # which revision is in force. Proposal heads never enter this query.
            rows = session.scalars(
                select(RequirementRevisionRow)
                .join(
                    RequirementRow,
                    (RequirementRow.active_revision_id == RequirementRevisionRow.id)
                    & (RequirementRow.id == RequirementRevisionRow.requirement_id),
                )
                .where(
                    RequirementRow.project_id == project_id,
                    RequirementRow.id != requirement_id,
                    RequirementRow.archived_at.is_(None),
                )
                .order_by(RequirementRow.id)
                .execution_options(yield_per=100)
            )
            candidates = (
                _source(project_id, row.requirement_id, row.id, row.content) for row in rows
            )
            source_req = aliased(RequirementRow)
            target_req = aliased(RequirementRow)
            links = session.execute(
                select(LinkRow.source_requirement_id, LinkRow.target_requirement_id)
                .join(source_req, source_req.id == LinkRow.source_requirement_id)
                .join(target_req, target_req.id == LinkRow.target_requirement_id)
                .where(
                    source_req.project_id == project_id,
                    target_req.project_id == project_id,
                    or_(
                        LinkRow.source_requirement_id == requirement_id,
                        LinkRow.target_requirement_id == requirement_id,
                    ),
                )
            ).all()
            linked_ids = frozenset(
                related_id for link in links for related_id in link if related_id != requirement_id
            )
            try:
                context, scope = self._selector.select(
                    target,
                    candidates,
                    linked_ids,
                    baseline.source if baseline is not None else None,
                    _attribute_bytes(baseline) + _attribute_bytes(proposed)
                    if baseline is not None and proposed is not None
                    else 0,
                )
            finally:
                rows.close()
            has_jira = session.scalar(
                select(
                    select(JiraBindingRow.requirement_id)
                    .where(JiraBindingRow.requirement_id == requirement_id)
                    .exists()
                )
            )
            material = AnalysisInput(
                target,
                context,
                RequirementFacts(
                    has_identifier=True,
                    has_priority=bool(revision.content.get('priority_id'))
                    or bool(revision.content.get('priority')),
                    has_requirement_links=bool(links),
                    has_jira_links=bool(has_jira),
                ),
                context_scope=scope,
            )
            return material, baseline, proposed
