import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from tracereq.infrastructure.persistence.database import create_database_engine
from tracereq.settings import Settings
from tracereq.web.app import create_app


def test_default_url_uses_postgresql(monkeypatch):
    monkeypatch.delenv('DATABASE_URL', raising=False)
    engine = create_database_engine(Settings(_env_file=None))
    try:
        assert engine.dialect.name == 'postgresql'
        assert engine.dialect.driver == 'psycopg'
    finally:
        engine.dispose()


@pytest.mark.parametrize('url', ['mysql://user:secret@localhost/example', 'invalid-secret'])
def test_invalid_database_url_is_rejected_without_disclosing_credentials(url):
    with pytest.raises(ValueError, match='PostgreSQL') as error:
        create_database_engine(Settings(_env_file=None, database_url=url))
    assert 'secret' not in str(error.value)


def test_app_startup_does_not_create_or_migrate_database(migrated_settings):
    engine = create_database_engine(migrated_settings)
    try:
        with engine.begin() as connection:
            connection.execute(text('CREATE TABLE sentinel (value TEXT NOT NULL)'))
            connection.execute(text("INSERT INTO sentinel VALUES ('unchanged')"))
        with TestClient(create_app(migrated_settings)) as client:
            assert client.get('/').status_code == 200
            assert client.get('/openapi.json').status_code == 200
        assert inspect(engine).get_table_names() == ['sentinel']
        with engine.connect() as connection:
            assert connection.execute(text('SELECT value FROM sentinel')).all() == [('unchanged',)]
    finally:
        engine.dispose()


def test_legacy_schema_is_untouched_and_unauthenticated_access_is_closed(migrated_settings):
    engine = create_database_engine(migrated_settings)
    statements = [
        'CREATE TABLE projects (id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL UNIQUE, '
        'description VARCHAR(1000) NOT NULL, created_at TIMESTAMP)',
        'CREATE TABLE requirements (id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), '
        'title VARCHAR(500) NOT NULL, description TEXT, requirement_type VARCHAR(14) NOT NULL, '
        'status VARCHAR(11), priority VARCHAR(8), source VARCHAR(500), author VARCHAR(200), '
        'created_at TIMESTAMP, updated_at TIMESTAMP)',
        'CREATE TABLE links (id INTEGER PRIMARY KEY, source_requirement_id INTEGER NOT NULL REFERENCES requirements(id), '
        'target_requirement_id INTEGER NOT NULL REFERENCES requirements(id), link_type VARCHAR(11) NOT NULL)',
        'CREATE TABLE requirement_history (id INTEGER PRIMARY KEY, requirement_id INTEGER NOT NULL REFERENCES requirements(id), '
        'changed_by VARCHAR(200), changed_at TIMESTAMP, change_type VARCHAR(50), old_values JSON, new_values JSON)',
        "INSERT INTO projects VALUES (1, 'Legacy', '', '2024-01-01 12:00:00')",
        "INSERT INTO requirements VALUES (1, 1, 'Old requirement', '', 'BUSINESS', 'DRAFT', 'MEDIUM', '', '', "
        "'2024-01-01 12:00:00', '2024-01-01 12:00:00')",
    ]
    try:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))
        with TestClient(create_app(migrated_settings)) as client:
            assert client.get('/').status_code == 200
            assert client.get('/api/projects').status_code == 401
            assert client.get('/api/projects/1/requirements/1').status_code == 401
        assert set(inspect(engine).get_table_names()) == {
            'projects',
            'requirements',
            'links',
            'requirement_history',
        }
        with engine.connect() as connection:
            assert connection.scalar(text('SELECT name FROM projects')) == 'Legacy'
            assert connection.scalar(text('SELECT title FROM requirements')) == 'Old requirement'
    finally:
        engine.dispose()
