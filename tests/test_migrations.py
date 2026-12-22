"""Проверка схемы миграций и сценариев на ней, включая необязательный PostgreSQL."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from tracereq.application.authentication import AuthenticationService
from tracereq.domain.identity import ExternalIdentity
from tracereq.infrastructure.persistence import migration
from tracereq.infrastructure.persistence.database import create_database_engine
from tracereq.infrastructure.persistence.history import SqlAlchemyHistoryRepository
from tracereq.infrastructure.persistence.identity import SqlAlchemyLoginSessionRepository
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.models import (
    Base,
    LoginSessionRow,
    RequirementRevisionRow,
    RequirementRow,
)
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.settings import Settings
from tracereq.web.app import create_app


def test_migrated_schema_matches_models_and_can_upgrade_again(migrated_settings):
    upgrade_database(migrated_settings)
    upgrade_database(migrated_settings)
    engine = create_database_engine(migrated_settings)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text('SELECT version_num FROM alembic_version')) == '0020'
            assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    finally:
        engine.dispose()


def test_session_upgrade_keeps_old_limits_and_downgrade_revokes_renewable_sessions(
    migrated_settings,
):
    if migrated_settings.database_url.startswith('sqlite:'):
        Path(migrated_settings.database_url.removeprefix('sqlite:///')).parent.mkdir(
            parents=True, exist_ok=True
        )
    engine = create_database_engine(migrated_settings)
    config = Config()
    config.set_main_option('script_location', str(Path(migration.__file__).with_name('migrations')))
    try:
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, '0019')
            connection.execute(
                text(
                    "INSERT INTO users (id, issuer, subject, username) VALUES (1, 'issuer', 'sub', 'user')"
                )
            )
            connection.execute(
                text(
                    'INSERT INTO login_sessions (token_digest, user_id, csrf_token, expires_at) '
                    "VALUES ('old', 1, 'csrf', '2030-01-01')"
                )
            )
            command.upgrade(config, '0020')
            assert connection.execute(
                select(
                    LoginSessionRow.expires_at,
                    LoginSessionRow.idle_expires_at,
                    LoginSessionRow.identity_expires_at,
                )
            ).one() == (datetime(2030, 1, 1), None, None)
            connection.execute(
                text(
                    'INSERT INTO login_sessions (token_digest, user_id, csrf_token, expires_at, '
                    "identity_expires_at, idle_expires_at) VALUES ('new', 1, 'csrf', '2030-01-01', "
                    "'2029-12-31', '2029-12-31')"
                )
            )
            command.downgrade(config, '0019')
            assert connection.execute(
                text('SELECT token_digest FROM login_sessions')
            ).scalars().all() == ['old']
    finally:
        engine.dispose()


def test_traceability_indexes_are_reversible_without_changing_links_or_history(migrated_settings):
    upgrade_database(migrated_settings)
    engine = create_database_engine(migrated_settings)
    config = Config()
    config.set_main_option('script_location', str(Path(migration.__file__).with_name('migrations')))
    expected = {
        ('links', 'source_requirement_id'),
        ('links', 'target_requirement_id'),
        ('requirement_history', 'requirement_id'),
    }

    def indexed_columns(connection):
        inspector = inspect(connection)
        return {
            (table, index['column_names'][0])
            for table in ('links', 'requirement_history')
            for index in inspector.get_indexes(table)
            if len(index['column_names']) == 1
        }

    try:
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            connection.execute(
                text("INSERT INTO projects (id, name, description) VALUES (1, 'P', '')")
            )
            connection.execute(
                text(
                    'INSERT INTO requirements (id, project_id, title, requirement_type) '
                    "VALUES (1, 1, 'A', 'BUSINESS'), (2, 1, 'B', 'BUSINESS')"
                )
            )
            connection.execute(
                text(
                    'INSERT INTO links (id, source_requirement_id, target_requirement_id, link_type) '
                    "VALUES (1, 1, 2, 'DEPENDS_ON')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO requirement_history (id, requirement_id, changed_by) VALUES (1, 1, 'Editor')"
                )
            )
            command.downgrade(config, '0018')
            assert expected.isdisjoint(indexed_columns(connection))
            command.upgrade(config, '0019')
            assert expected <= indexed_columns(connection)
            assert connection.execute(
                text('SELECT source_requirement_id, target_requirement_id FROM links')
            ).one() == (1, 2)
            assert connection.execute(
                text('SELECT requirement_id, changed_by FROM requirement_history')
            ).one() == (1, 'Editor')
    finally:
        engine.dispose()


def test_context_upgrade_preserves_saved_model_and_allows_downgrade(migrated_settings):
    if migrated_settings.database_url.startswith('sqlite:'):
        Path(migrated_settings.database_url.removeprefix('sqlite:///')).parent.mkdir(
            parents=True, exist_ok=True
        )
    engine = create_database_engine(migrated_settings)
    config = Config()
    config.set_main_option('script_location', str(Path(migration.__file__).with_name('migrations')))
    try:
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, '0017')
            connection.execute(
                text("INSERT INTO projects (id, name, description) VALUES (1, 'Test', '')")
            )
            connection.execute(
                text(
                    "INSERT INTO analysis_settings (project_id, enabled, model) VALUES (1, true, 'custom')"
                )
            )
            command.upgrade(config, '0018')
            row = connection.execute(
                text(
                    'SELECT model, enabled, context_limit, context_max_bytes, glossary FROM analysis_settings'
                )
            ).one()
            assert tuple(row) == ('custom', True, None, None, None)
            command.downgrade(config, '0017')
            assert connection.scalar(text('SELECT model FROM analysis_settings')) == 'custom'
    finally:
        engine.dispose()


def test_project_requirement_history_links_and_rollback_on_migrated_schema(
    migrated_settings, login_client
):
    upgrade_database(migrated_settings)
    app = create_app(migrated_settings)
    with TestClient(app) as client:
        login_client(app, client)
        response = client.post('/api/projects', json={'name': 'Migrated project'})
        assert response.status_code == 201, response.text
        project_id = response.json()['id']
        prefix = f'/api/projects/{project_id}'
        first = client.post(
            f'{prefix}/requirements',
            json={'title': 'First', 'requirement_type': 'Бизнес-требование'},
        )
        assert first.status_code == 201, first.text
        first_id = first.json()['id']
        second = client.post(
            f'{prefix}/requirements',
            json={'title': 'Second', 'requirement_type': 'Функциональное требование'},
        )
        assert second.status_code == 201, second.text
        second_id = second.json()['id']
        link = client.post(
            f'{prefix}/links',
            json={'source_id': first_id, 'target_id': second_id, 'link_type': 'Зависит от'},
        )
        assert link.status_code == 201, link.text
        head = client.get(f'{prefix}/requirements/{first_id}/proposals').json()[0][
            'head_revision_id'
        ]
        assert (
            client.put(
                f'{prefix}/requirements/{first_id}',
                json={'title': 'Updated', 'expected_revision_id': head},
            ).status_code
            == 200
        )
        history = client.get(f'{prefix}/requirements/{first_id}/history').json()
        assert len(history) == 2
        assert history[0]['new_values']['title'] == 'Updated'
        # A uniqueness violation rolls back; the next request remains usable.
        assert client.post('/api/projects', json={'name': 'Migrated project'}).status_code == 409
        assert client.get(f'{prefix}/requirements/{first_id}').json()['title'] == 'Updated'
        assert len(client.get(f'{prefix}/requirements').json()) == 2
        assert client.delete(f'/api/projects/{project_id}').status_code == 200
        assert client.get('/api/projects').json() == []


def test_upgrade_refuses_unversioned_data_without_changing_file(tmp_path):
    path = tmp_path / 'legacy.sqlite'
    settings = Settings(_env_file=None, database_url=f'sqlite:///{path.as_posix()}')
    engine = create_database_engine(settings)
    try:
        with engine.begin() as connection:
            connection.execute(text('CREATE TABLE sentinel (value TEXT)'))
            connection.execute(text("INSERT INTO sentinel VALUES ('keep')"))
        before = path.read_bytes()
        with pytest.raises(ValueError, match='Unversioned'):
            upgrade_database(settings)
        assert path.read_bytes() == before
        assert inspect(engine).get_table_names() == ['sentinel']
    finally:
        engine.dispose()


def test_history_failure_rolls_back_requirement_on_migrated_schema(
    migrated_settings, monkeypatch, login_client
):
    upgrade_database(migrated_settings)
    app = create_app(migrated_settings)
    with TestClient(app, raise_server_exceptions=False) as client:
        login_client(app, client)
        project = client.post('/api/projects', json={'name': 'Rollback project'}).json()
        prefix = f'/api/projects/{project["id"]}/requirements'

        def fail_history(*args, **kwargs):
            raise RuntimeError('Simulated history storage failure')

        with monkeypatch.context() as patch:
            patch.setattr(SqlAlchemyHistoryRepository, 'add', fail_history)
            response = client.post(
                prefix, json={'title': 'Must roll back', 'requirement_type': 'Бизнес-требование'}
            )
            assert response.status_code == 500
        assert client.get(prefix).json() == []
        response = client.post(
            prefix, json={'title': 'After rollback', 'requirement_type': 'Бизнес-требование'}
        )
        assert response.status_code == 201
        assert len(client.get(f'{prefix}/{response.json()["id"]}/history').json()) == 1


def test_plain_postgresql_url_uses_psycopg3_without_connecting():
    engine = create_database_engine(
        Settings(_env_file=None, database_url='postgresql://localhost/tracereq')
    )
    try:
        assert engine.dialect.driver == 'psycopg'
    finally:
        engine.dispose()


def test_identity_migration_preserves_stage1_rows_and_links(migrated_settings):
    # Prepare a database at the previous released schema, including dependent rows.
    if migrated_settings.database_url.startswith('sqlite:'):
        Path(migrated_settings.database_url.removeprefix('sqlite:///')).parent.mkdir(
            parents=True, exist_ok=True
        )
    engine = create_database_engine(migrated_settings)
    try:
        config = Config()
        config.set_main_option(
            'script_location', str(Path(migration.__file__).with_name('migrations'))
        )
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, '0001')
            connection.execute(
                text("INSERT INTO projects (id, name, description) VALUES (1, 'Stage 1', '')")
            )
            connection.execute(
                text(
                    'INSERT INTO requirements (id, project_id, title, requirement_type, author) '
                    "VALUES (1, 1, 'First', 'BUSINESS', 'Historical author'), (2, 1, 'Second', 'BUSINESS', '')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO links (id, source_requirement_id, target_requirement_id, link_type) VALUES (1, 1, 2, 'DEPENDS_ON')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO requirement_history (id, requirement_id, changed_by) VALUES (1, 1, 'Historical author')"
                )
            )
        upgrade_database(migrated_settings)
        with engine.connect() as connection:
            assert connection.execute(
                text('SELECT author, author_user_id FROM requirements WHERE id = 1')
            ).one() == ('Historical author', None)
            assert connection.scalar(text('SELECT COUNT(*) FROM links')) == 1
            assert connection.execute(
                text('SELECT changed_by, changed_by_user_id FROM requirement_history')
            ).one() == ('Historical author', None)
            assert connection.scalar(text('SELECT COUNT(*) FROM users')) == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize('conflict', [False, True], ids=['deduplicate', 'reject-conflict'])
def test_link_catalog_migration_preserves_or_refuses_legacy_links(migrated_settings, conflict):
    if migrated_settings.database_url.startswith('sqlite:'):
        Path(migrated_settings.database_url.removeprefix('sqlite:///')).parent.mkdir(
            parents=True, exist_ok=True
        )
    engine = create_database_engine(migrated_settings)
    config = Config()
    config.set_main_option('script_location', str(Path(migration.__file__).with_name('migrations')))
    try:
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, '0001')
            connection.execute(
                text("INSERT INTO projects (id, name, description) VALUES (1, 'Legacy', '')")
            )
            connection.execute(
                text(
                    'INSERT INTO requirements (id, project_id, title, requirement_type, author) '
                    "VALUES (1, 1, 'First', 'BUSINESS', ''), (2, 1, 'Second', 'BUSINESS', '')"
                )
            )
            connection.execute(
                text(
                    'INSERT INTO links (id, source_requirement_id, target_requirement_id, link_type) '
                    "VALUES (3, 2, 1, 'CONTRADICTS'), (7, 1, 2, 'CONTRADICTS')"
                )
            )
            if conflict:
                connection.execute(
                    text(
                        'INSERT INTO links (id, source_requirement_id, target_requirement_id, link_type) '
                        "VALUES (9, 1, 2, 'DEPENDS_ON')"
                    )
                )
            command.upgrade(config, '0009')
        if conflict:
            with pytest.raises(RuntimeError, match='Разные типы связей'):
                upgrade_database(migrated_settings)
            with engine.begin() as connection:
                assert connection.scalar(text('SELECT version_num FROM alembic_version')) == '0009'
                assert connection.scalar(text('SELECT COUNT(*) FROM links')) == 3
                assert 'link_type_entries' not in inspect(connection).get_table_names()
                connection.execute(text('DELETE FROM links WHERE id = 9'))
        upgrade_database(migrated_settings)
        with engine.connect() as connection:
            assert connection.execute(
                text('SELECT id, source_requirement_id, target_requirement_id FROM links')
            ).all() == [(3, 1, 2)]
            assert connection.execute(
                text('SELECT source_id, target_id, link_id FROM link_slots ORDER BY source_id')
            ).all() == [(1, 2, 3), (2, 1, 3)]
            assert connection.execute(
                text(
                    'SELECT t.project_id, t.code, t.is_symmetric FROM links l '
                    'JOIN link_type_entries t ON t.id=l.link_type_id'
                )
            ).one() == (1, 'CONTRADICTS', True)
    finally:
        engine.dispose()


def test_failed_login_does_not_commit_user_without_session(migrated_settings, monkeypatch):
    upgrade_database(migrated_settings)
    engine = create_database_engine(migrated_settings)
    from sqlalchemy.orm import sessionmaker

    def fail_session(*args):
        raise RuntimeError('session write failed')

    identity = ExternalIdentity(
        'https://identity.test/realms/tracereq',
        'subject',
        'user',
        datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=5),
    )
    try:
        with monkeypatch.context() as patch:
            patch.setattr(SqlAlchemyLoginSessionRepository, 'add', fail_session)
            with pytest.raises(RuntimeError, match='session write failed'):
                with SqlAlchemyUnitOfWork(sessionmaker(engine)) as uow:
                    AuthenticationService(uow).login(identity, 3600)
        with engine.connect() as connection:
            assert connection.scalar(text('SELECT COUNT(*) FROM users')) == 0
            assert connection.scalar(text('SELECT COUNT(*) FROM login_sessions')) == 0
    finally:
        engine.dispose()


def test_revision_migration_preserves_approved_content_and_unknown_provenance(migrated_settings):
    if migrated_settings.database_url.startswith('sqlite:'):
        Path(migrated_settings.database_url.removeprefix('sqlite:///')).parent.mkdir(
            parents=True, exist_ok=True
        )
    engine = create_database_engine(migrated_settings)
    try:
        config = Config()
        config.set_main_option(
            'script_location', str(Path(migration.__file__).with_name('migrations'))
        )
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, '0003')
            connection.execute(
                text("INSERT INTO projects (id, name, description) VALUES (1, 'Old', '')")
            )
            connection.execute(
                text(
                    "INSERT INTO requirements (id, project_id, title, description, requirement_type, status, source, author) VALUES (1, 1, 'Accepted', 'Old body', 'BUSINESS', 'APPROVED', 'Legacy document', 'Old author')"
                )
            )
        upgrade_database(migrated_settings)
        from sqlalchemy.orm import Session

        with Session(engine) as session:
            row = session.get(RequirementRow, 1)
            revision = session.scalar(
                select(RequirementRevisionRow).where(
                    RequirementRevisionRow.id == row.active_revision_id
                )
            )
            assert row.creator_role == 'legacy'
            assert row.author_user_id is None
            assert revision.editor_user_id is None
            assert revision.created_at is None
            assert revision.content['legacy_source'] == 'Legacy document'
            assert revision.content['sources'] == []
            assert revision.content['title'] == 'Accepted'
            assert revision.content['description'] == 'Old body'
            assert revision.content['priority'] == 'Средний'
            assert revision.content['status'] == 'Утверждено'
    finally:
        engine.dispose()


def test_display_name_migration_keeps_existing_users(migrated_settings):
    if migrated_settings.database_url.startswith('sqlite:'):
        Path(migrated_settings.database_url.removeprefix('sqlite:///')).parent.mkdir(
            parents=True, exist_ok=True
        )
    engine = create_database_engine(migrated_settings)
    try:
        config = Config()
        config.set_main_option(
            'script_location', str(Path(migration.__file__).with_name('migrations'))
        )
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, '0011')
            connection.execute(
                text(
                    "INSERT INTO users (id, issuer, subject, username) VALUES (17, 'https://identity.test', 'stable', 'existing')"
                )
            )
        upgrade_database(migrated_settings)
        with engine.connect() as connection:
            row = connection.execute(
                text('SELECT id, username, display_name FROM users WHERE id=17')
            ).one()
            assert tuple(row) == (17, 'existing', None)
    finally:
        engine.dispose()
