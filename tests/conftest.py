import json
import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import make_url

from tracereq.application.authentication import AuthenticationService
from tracereq.domain.identity import ExternalIdentity
from tracereq.infrastructure.persistence.database import create_database_engine
from tracereq.infrastructure.persistence.models import Base
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.settings import Settings
from tracereq.web.app import create_app


@pytest.fixture(params=['sqlite', 'postgresql'])
def migrated_settings(request, tmp_path):
    if request.param == 'sqlite':
        yield Settings(
            _env_file=None, database_url=f'sqlite:///{tmp_path.as_posix()}/new/db.sqlite'
        )
        return
    database_url = os.environ.get('TRACEREQ_TEST_POSTGRES_URL')
    if not database_url:
        pytest.skip('Set TRACEREQ_TEST_POSTGRES_URL for PostgreSQL integration checks')
    if make_url(database_url).get_backend_name() != 'postgresql':
        pytest.fail('TRACEREQ_TEST_POSTGRES_URL must point to PostgreSQL')
    engine = create_database_engine(Settings(_env_file=None, database_url=database_url))
    schema = f'tracereq_test_{uuid.uuid4().hex}'
    with engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        url = engine.url.update_query_dict({'options': f'-csearch_path={schema}'})
        yield Settings(_env_file=None, database_url=url.render_as_string(hide_password=False))
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


@pytest.fixture
def analysis_events(caplog):
    logger = 'tracereq.web.analysis_execution'
    caplog.set_level('INFO', logger=logger)

    def events():
        return [
            json.loads(record.getMessage().removeprefix('analysis_timing '))
            for record in caplog.records
            if record.name == logger and record.getMessage().startswith('analysis_timing ')
        ]

    return events


@pytest.fixture
def app():
    return create_app(Settings(_env_file=None, database_url='sqlite:///:memory:'))


@pytest.fixture
def login_client():
    def login(app, client, username='test-user', subject=None, is_system_admin=True):
        identity = ExternalIdentity(
            'https://identity.test/realms/tracereq',
            subject or username,
            username,
            datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
            is_system_admin,
        )
        with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
            token, principal = AuthenticationService(uow).login(identity, 3600)
        client.cookies.set('tracereq_session', token)
        client.headers['X-CSRF-Token'] = principal.session.csrf_token
        return principal

    return login


@pytest.fixture
def client(app, login_client):
    with TestClient(app) as client:
        # Only the explicitly configured, per-test in-memory database is initialized.
        Base.metadata.create_all(app.state.session_factory.kw['bind'])
        login_client(app, client)
        yield client


@pytest.fixture
def login_as(app, client, login_client):
    return lambda username, subject=None, is_system_admin=True: login_client(
        app, client, username, subject, is_system_admin
    )


@pytest.fixture
def project(client):
    response = client.post('/api/projects', json={'name': 'Проект', 'description': 'Описание'})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def requirement_factory(client, project):
    def create(**overrides):
        payload = {'title': 'Требование', 'requirement_type': 'Бизнес-требование'} | overrides
        response = client.post(f'/api/projects/{project["id"]}/requirements', json=payload)
        assert response.status_code == 201, response.text
        return response.json()

    return create
