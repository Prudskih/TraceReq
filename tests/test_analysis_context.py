"""Реальное чтение редакций и фактов из изолированной SQLite без внешнего ИИ."""

from contextlib import contextmanager
from datetime import datetime

import pytest
from sqlalchemy import event
from sqlalchemy.orm import sessionmaker

from tracereq.domain.enums import LinkType, RequirementType
from tracereq.domain.errors import InvalidInput, NotFound
from tracereq.infrastructure.persistence.analysis import SqlAlchemyAnalysisContextReader
from tracereq.infrastructure.persistence.database import create_database_engine
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.models import (
    Base,
    JiraBindingRow,
    LinkRow,
    ProjectRow,
    RequirementProposalRow,
    RequirementRevisionRow,
    RequirementRow,
)
from tracereq.settings import Settings


@pytest.fixture
def database(tmp_path):
    engine = create_database_engine(
        Settings(_env_file=None, database_url=f'sqlite:///{tmp_path.as_posix()}/analysis.db')
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine)
    with factory.begin() as session:
        session.add_all([ProjectRow(id=1, name='A'), ProjectRow(id=2, name='B')])
    try:
        yield factory
    finally:
        engine.dispose()


@contextmanager
def revision(database, *, project_id=1, active=False, requirement_id=None, **content):
    with database.begin() as session:
        requirement = (
            session.get(RequirementRow, requirement_id)
            if requirement_id is not None
            else RequirementRow(
                project_id=project_id,
                title='Изменяемая проекция',
                requirement_type=RequirementType.BUSINESS,
            )
        )
        session.add(requirement)
        session.flush()
        proposal = RequirementProposalRow(
            requirement_id=requirement.id,
            creator_name='Author',
            creator_role='analyst',
            review_state='draft',
        )
        session.add(proposal)
        session.flush()
        row = RequirementRevisionRow(
            requirement_id=requirement.id,
            proposal_id=proposal.id,
            number=1,
            editor_name='Editor',
            content={'title': 'Редакция', 'description': 'Точный текст.', **content},
        )
        session.add(row)
        session.flush()
        proposal.head_revision_id = row.id
        if active:
            requirement.active_revision_id = row.id
        ids = (requirement.id, row.id)
    yield ids


def test_only_active_revisions_of_other_requirements_in_same_project(database):
    with revision(database) as target, revision(database, active=True) as active:
        with revision(database, requirement_id=active[0], title='Новое предложение'):
            with revision(database), revision(database, active=True, project_id=2):
                result = SqlAlchemyAnalysisContextReader(database).load(1, *target)
    assert result.target.requirement_id == target[0]
    assert result.target.title == 'Редакция'
    assert [(s.requirement_id, s.revision_id) for s in result.context] == [active]
    assert result.context[0].title == 'Редакция'


def test_selected_draft_and_historical_revision_remain_analyzable(database):
    with revision(database) as original:
        with revision(database, requirement_id=original[0], active=True, title='Действующая'):
            result = SqlAlchemyAnalysisContextReader(database).load(1, *original)
    assert result.target.title == 'Редакция'
    assert result.context == ()


def test_archived_active_revision_is_excluded_until_restored(database):
    with revision(database) as target, revision(database, active=True) as related:
        with database.begin() as session:
            session.get(RequirementRow, related[0]).archived_at = datetime(2026, 11, 28)
        reader = SqlAlchemyAnalysisContextReader(database)
        result = reader.load(1, *target)
        assert result.context == ()
        assert result.context_scope.eligible_count == 0
        with database.begin() as session:
            session.get(RequirementRow, related[0]).archived_at = None
        result = reader.load(1, *target)
        assert [s.requirement_id for s in result.context] == [related[0]]


@pytest.mark.parametrize('kind', ['project', 'requirement', 'revision'])
def test_target_is_bound_to_project_requirement_and_revision(database, kind):
    with revision(database) as target, revision(database) as other:
        args = {
            'project': (2, *target),
            'requirement': (1, other[0], target[1]),
            'revision': (1, target[0], 999),
        }
        with pytest.raises(NotFound):
            SqlAlchemyAnalysisContextReader(database).load(*args[kind])


def test_priority_comes_from_selected_snapshot_not_current_projection(database):
    with revision(database) as target:
        with revision(database, requirement_id=target[0], priority='Высокий') as proposal:
            reader = SqlAlchemyAnalysisContextReader(database)
            assert reader.load(1, *target).facts.has_priority is False
            assert reader.load(1, *proposal).facts.has_priority is True


def test_links_and_jira_are_facts_without_loading_tokens_or_contacts(database):
    with revision(database) as target, revision(database) as other:
        with database.begin() as session:
            session.add(
                LinkRow(
                    source_requirement_id=other[0],
                    target_requirement_id=target[0],
                    link_type=LinkType.DEPENDS_ON,
                )
            )
            session.add(JiraBindingRow(requirement_id=target[0], issue_id='1', issue_key='SCRUM-1'))
        facts = SqlAlchemyAnalysisContextReader(database).load(1, *target).facts
    assert facts.has_requirement_links and facts.has_jira_links and facts.has_traceability


def test_cross_project_link_does_not_prove_traceability(database):
    with revision(database) as target, revision(database, project_id=2) as other:
        with database.begin() as session:
            session.add(
                LinkRow(
                    source_requirement_id=other[0],
                    target_requirement_id=target[0],
                    link_type=LinkType.DEPENDS_ON,
                )
            )
        assert not SqlAlchemyAnalysisContextReader(database).load(1, *target).facts.has_traceability


def test_connection_returned_before_external_analysis_can_start(database):
    engine = database.kw['bind']
    checked_out = []
    event.listen(engine, 'checkout', lambda *args: checked_out.append(1))
    event.listen(engine, 'checkin', lambda *args: checked_out.pop())
    with revision(database) as target:
        result = SqlAlchemyAnalysisContextReader(database).load(1, *target)
    assert checked_out == []
    assert result.target.description == 'Точный текст.'


@pytest.mark.parametrize('content', [{'title': 123}, {'description': []}])
def test_malformed_snapshot_does_not_become_invented_text(database, content):
    with revision(database, **content) as target:
        with pytest.raises(InvalidInput):
            SqlAlchemyAnalysisContextReader(database).load(1, *target)


def test_archive_between_ranking_and_reload_keeps_original_snapshot(migrated_settings):
    upgrade_database(migrated_settings)
    engine = create_database_engine(migrated_settings)
    factory = sessionmaker(engine)
    try:
        if engine.dialect.name == 'sqlite':
            with engine.connect() as connection:
                assert connection.exec_driver_sql('PRAGMA journal_mode=WAL').scalar() == 'wal'
        with factory.begin() as session:
            session.add(ProjectRow(id=1, name='Snapshot'))
        with revision(factory) as target, revision(factory, active=True) as related:

            def fits(material):
                # The mandatory budget check runs after ranking and before loading texts.
                if not material.context:
                    with factory.begin() as writer:
                        writer.get(RequirementRow, related[0]).archived_at = datetime(2026, 12, 18)
                return True

            preview = SqlAlchemyAnalysisContextReader(factory, fits=fits).preview(1, *target)
            assert [item.revision_id for item in preview.context] == [related[1]]
            assert preview.candidates[0].excluded_by is None
            assert SqlAlchemyAnalysisContextReader(factory).load(1, *target).context == ()
    finally:
        engine.dispose()
