"""HTTP-сценарии Jira с управляемым внешним адаптером на PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, update

from tracereq.domain.jira import JiraIssue, JiraProject, JiraTokens, JiraUnavailable
from tracereq.infrastructure.persistence.jira import SqlAlchemyJiraRepository
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.models import (
    JiraBindingRow,
    JiraConnectionRow,
    JiraGrantRow,
    JiraOAuthStateRow,
)
from tracereq.web.app import create_app


class FakeJira:
    client_id = 'test-client'

    def __init__(self):
        self.exchanges = 0
        self.refreshes = 0
        self.calls = []
        self.failed = False
        self.moved = False
        self.status = 'To Do'
        self.refresh_token = 'refresh-0'

    def authorization_url(self, state):
        return 'https://auth.atlassian.com/authorize?' + urlencode({'state': state})

    def exchange(self, code):
        self.exchanges += 1
        self.refresh_token = f'refresh-{self.exchanges}'
        return JiraTokens(
            'access-secret',
            self.refresh_token,
            datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
        )

    def account_id(self, token):
        return 'same-atlassian-account'

    def refresh(self, token):
        assert token == self.refresh_token
        if self.failed:
            raise JiraUnavailable()
        self.refreshes += 1
        self.refresh_token += '-next'
        return JiraTokens(
            'rotated-access',
            self.refresh_token,
            datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1),
        )

    def project(self, token, site, key):
        return JiraProject(
            '00000000-0000-0000-0000-000000000001', site, '100' if key == 'SCRUM' else '200', key
        )

    def issue(self, token, cloud_id, key):
        self.calls.append(key)
        if self.failed:
            raise JiraUnavailable()
        number = key.rsplit('-', 1)[-1] if '-' in key else key
        project_id = '200' if key.startswith('OTHER') or self.moved else '100'
        return JiraIssue(number, 'SCRUM-' + number, project_id, '<Summary>', self.status)


@pytest.fixture
def jira(migrated_settings, login_client):
    upgrade_database(migrated_settings)
    provider = FakeJira()
    settings = migrated_settings.model_copy(
        update={
            'jira_client_id': provider.client_id,
            'jira_client_secret': 'test-secret',
            'jira_token_key': Fernet.generate_key().decode(),
        }
    )
    # model_copy does not validate SecretStr input.
    settings = type(settings).model_validate(settings.model_dump())
    app = create_app(settings, jira_provider=provider)
    with TestClient(app) as client:
        login_client(app, client)
        project = client.post('/api/projects', json={'name': 'Jira project'}).json()
        base = f'/api/projects/{project["id"]}'
        reqs = [
            client.post(
                base + '/requirements',
                json={'title': f'R{i}', 'requirement_type': 'Бизнес-требование'},
            ).json()
            for i in range(2)
        ]

        def start(key='SCRUM'):
            response = client.post(
                base + '/jira/connect',
                json={'site_url': 'https://tracereq.atlassian.net/', 'project_key': key},
            )
            assert response.status_code == 200, response.text
            return parse_qs(urlsplit(response.json()['authorization_url']).query)['state'][0]

        def complete(state=None, **params):
            return client.get(
                '/auth/jira/callback',
                params={'state': state or start(), 'code': 'code', **params},
                follow_redirects=False,
            )

        yield SimpleNamespace(
            app=app,
            client=client,
            provider=provider,
            project=project,
            base=base,
            reqs=reqs,
            start=start,
            complete=complete,
            route=base + f'/requirements/{reqs[0]["id"]}/jira',
        )


def test_oauth_state_bound_to_session_once_and_secrets_are_encrypted(jira, login_client):
    f = jira
    state = f.start()
    with f.app.state.session_factory() as session:
        row = session.scalars(select(JiraOAuthStateRow)).one()
        assert row.digest != state and len(row.digest) == 64
    with TestClient(f.app) as other:
        login_client(f.app, other)
        assert (
            other.get('/auth/jira/callback', params={'state': state, 'code': 'stolen'}).status_code
            == 400
        )
    assert f.provider.exchanges == 0
    result = f.complete(state)
    assert result.status_code == 303
    assert result.headers['location'] == f'/project/{f.project["id"]}/settings?jira=connected'
    assert f.complete(state).status_code == 400 and f.provider.exchanges == 1
    with f.app.state.session_factory() as session:
        grant = session.scalars(select(JiraGrantRow)).one()
        assert grant.access != 'access-secret' and grant.refresh != f.provider.refresh_token
        assert f.app.state.jira_cipher.decrypt(grant.access) == 'access-secret'
    config = f.client.get(f.base + '/jira').json()
    assert set(config) == {'configured', 'connected', 'site_url', 'project_key'}
    assert config['connected'] and config['project_key'] == 'SCRUM'


@pytest.mark.parametrize('failure', ['expired', 'denied', 'exchange-failed'])
def test_failed_oauth_cannot_connect_or_replay(jira, failure, monkeypatch):
    f = jira
    state = f.start()
    if failure == 'expired':
        with f.app.state.session_factory.begin() as session:
            session.execute(update(JiraOAuthStateRow).values(expires_at=datetime(2000, 1, 1)))
    if failure == 'exchange-failed':

        def fail(code):
            raise JiraUnavailable()

        monkeypatch.setattr(f.provider, 'exchange', fail)
    result = f.complete(state, **({'error': 'access_denied'} if failure == 'denied' else {}))
    assert result.status_code == (503 if failure == 'exchange-failed' else 400)
    assert not f.client.get(f.base + '/jira').json()['connected']
    assert f.complete(state).status_code == 400


def test_many_to_many_statuses_and_outage_do_not_change_requirement(jira):
    f = jira
    assert f.complete().status_code == 303
    before = f.client.get(f.base + f'/requirements/{f.reqs[0]["id"]}').json()
    for key in ('SCRUM-1', 'SCRUM-2'):
        assert f.client.post(f.route, json={'issue_key': key}).status_code == 201
    other = f.base + f'/requirements/{f.reqs[1]["id"]}/jira'
    assert f.client.post(other, json={'issue_key': 'SCRUM-1'}).status_code == 201
    assert f.client.post(f.route, json={'issue_key': 'SCRUM-1'}).status_code == 409
    assert f.client.post(f.route, json={'issue_key': 'OTHER-3'}).status_code == 400
    assert f.client.get(f.route).json()['issues'][0]['status'] == 'To Do'
    f.provider.status = 'Done'
    assert f.client.get(f.route).json()['issues'][0]['status'] == 'Done'
    f.provider.failed = True
    issues = f.client.get(f.route).json()['issues']
    assert len(issues) == 2
    assert all(
        item['status'] is None and item['summary'] is None and not item['available']
        for item in issues
    )
    assert issues[0]['url'] == 'https://tracereq.atlassian.net/browse/SCRUM-1'
    assert f.client.delete(f.route + '/1').status_code == 204  # Works without Jira.
    after = f.client.get(f.base + f'/requirements/{f.reqs[0]["id"]}').json()
    assert before == after


def test_moved_task_is_unavailable_and_wrong_project_cannot_replace_bindings(jira):
    f = jira
    assert f.complete().status_code == 303
    assert f.client.post(f.route, json={'issue_key': 'SCRUM-1'}).status_code == 201
    assert f.complete(f.start('OTHER')).status_code == 409
    assert f.client.get(f.base + '/jira').json()['project_key'] == 'SCRUM'
    f.provider.moved = True
    issue = f.client.get(f.route).json()['issues'][0]
    assert not issue['available'] and issue['status'] is None


def test_valid_grant_needs_no_write_for_binding_or_reading_issues(jira):
    f = jira
    assert f.complete().status_code == 303
    engine = f.app.state.session_factory.kw['bind']
    statements = []

    def record_grants(conn, cursor, statement, parameters, context, executemany):
        if 'jira_grants' in statement.lower():
            statements.append(statement.strip().split()[0].upper())

    event.listen(engine, 'before_cursor_execute', record_grants)
    try:
        assert f.client.post(f.route, json={'issue_key': 'SCRUM-1'}).status_code == 201
        assert f.client.get(f.route).json()['issues'][0]['available']
    finally:
        event.remove(engine, 'before_cursor_execute', record_grants)
    assert statements == ['SELECT', 'SELECT']
    assert f.provider.refreshes == 0


def test_shared_grant_refresh_is_saved_before_later_failure(jira):
    f = jira
    assert f.complete().status_code == 303
    assert f.client.post(f.route, json={'issue_key': 'SCRUM-1'}).status_code == 201
    # A second TraceReq project reconnects the same Atlassian account.
    other = f.client.post('/api/projects', json={'name': 'Same grant'}).json()['id']
    state = parse_qs(
        urlsplit(
            f.client.post(
                f'/api/projects/{other}/jira/connect',
                json={'site_url': 'https://tracereq.atlassian.net', 'project_key': 'SCRUM'},
            ).json()['authorization_url']
        ).query
    )['state'][0]
    assert f.complete(state).status_code == 303
    with f.app.state.session_factory.begin() as session:
        assert session.scalar(select(func.count()).select_from(JiraGrantRow)) == 1
        assert session.scalar(select(func.count()).select_from(JiraConnectionRow)) == 2
        session.execute(update(JiraGrantRow).values(expires_at=datetime(2000, 1, 1)))
    # Duplicate binding fails after refresh; rotating token still must be committed.
    assert f.client.post(f.route, json={'issue_key': 'SCRUM-1'}).status_code == 409
    assert f.provider.refreshes == 1
    assert f.client.get(f.route).json()['issues'][0]['available']
    assert f.provider.refreshes == 1
    with f.app.state.session_factory() as session:
        assert (
            f.app.state.jira_cipher.decrypt(session.scalars(select(JiraGrantRow)).one().refresh)
            == f.provider.refresh_token
        )


def test_jira_permissions_csrf_isolation_and_cleanup(jira, login_client):
    f = jira
    assert f.complete().status_code == 303
    assert f.client.post(f.route, json={'issue_key': 'SCRUM-1'}).status_code == 201
    user = login_client(f.app, f.client, 'viewer', is_system_admin=False).user
    assert f.client.get(f.route).status_code == 404
    login_client(f.app, f.client)
    assert f.client.post(f.base + '/members', json={'user_id': user.id}).status_code == 201
    login_client(f.app, f.client, 'viewer', is_system_admin=False)
    assert f.client.get(f.route).status_code == 200
    assert f.client.get(f.base + '/jira').status_code == 403
    assert (
        f.client.post(
            f.base + '/jira/connect',
            json={'site_url': 'https://tracereq.atlassian.net', 'project_key': 'SCRUM'},
        ).status_code
        == 403
    )
    assert f.client.post(f.route, json={'issue_key': 'SCRUM-2'}).status_code == 403
    assert f.client.delete(f.route + '/1').status_code == 403
    login_client(f.app, f.client)
    assert (
        f.client.put(f.base + f'/members/{user.id}/roles', json={'roles': ['analyst']}).status_code
        == 200
    )
    login_client(f.app, f.client, 'viewer', is_system_admin=False)
    assert f.client.post(f.route, json={'issue_key': 'SCRUM-2'}).status_code == 201
    assert f.client.delete(f.route + '/2').status_code == 204
    del f.client.headers['X-CSRF-Token']
    assert f.client.delete(f.route + '/1').status_code == 403
    login_client(f.app, f.client)
    assert f.client.delete('/api/projects/' + str(f.project['id'])).status_code == 200
    with f.app.state.session_factory() as session:
        for row in (JiraBindingRow, JiraConnectionRow, JiraGrantRow, JiraOAuthStateRow):
            assert session.scalar(select(func.count()).select_from(row)) == 0


def test_concurrent_expiry_refreshes_shared_grant_only_once(jira, login_client, monkeypatch):
    f = jira
    assert f.complete().status_code == 303
    assert f.client.post(f.route, json={'issue_key': 'SCRUM-1'}).status_code == 201
    with f.app.state.session_factory.begin() as session:
        session.execute(update(JiraGrantRow).values(expires_at=datetime(2000, 1, 1)))
    # Both callers must observe the stale value before either can rotate it.
    barrier = Barrier(2)
    read_grant = SqlAlchemyJiraRepository.grant

    def synchronized_grant(self, grant_id, *, lock=False):
        grant = read_grant(self, grant_id, lock=lock)
        if not lock:
            barrier.wait(timeout=10)
        return grant

    monkeypatch.setattr(SqlAlchemyJiraRepository, 'grant', synchronized_grant)
    with TestClient(f.app) as first, TestClient(f.app) as second:
        for client in (first, second):
            login_client(f.app, client)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda client: client.get(f.route), (first, second)))
        assert all(
            response.status_code == 200 and response.json()['issues'][0]['available']
            for response in responses
        )
        assert f.provider.refreshes == 1
