from datetime import UTC, datetime, timedelta
from io import BytesIO
from threading import Event
from time import monotonic, sleep

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import func, select, update

from tracereq.application.requirement_archive import purge_archive_batch
from tracereq.domain.access import ProjectRole
from tracereq.domain.approvals import ApprovalAction, ApprovalMode
from tracereq.domain.entities import ARCHIVE_RETENTION
from tracereq.domain.jira import JiraBinding
from tracereq.infrastructure.persistence import archive_cleanup
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.models import (
    ApprovalDecisionRow,
    ApprovalRoundRow,
    LinkRow,
    LinkSlotRow,
    RequirementRow,
)
from tracereq.infrastructure.persistence.requirements import SqlAlchemyRequirementRepository
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.settings import Settings
from tracereq.web.app import create_app


def add_member(app, project_id, user_id, role):
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        uow.memberships.add(project_id, user_id)
        uow.memberships.set_roles(project_id, user_id, frozenset({role}))
        uow.commit()


def create_requirement(client, collection, title):
    response = client.post(
        collection, json={'title': title, 'requirement_type': 'Бизнес-требование'}
    )
    assert response.status_code == 201, response.text
    return response.json()['id']


def test_archive_permissions_and_author_can_restore_preserving_history_and_round(
    app, client, project, login_as
):
    project_id = project['id']
    collection = f'/api/projects/{project_id}/requirements'
    archive_page = f'/project/{project_id}/archive'
    author = login_as('author', is_system_admin=False).user
    add_member(app, project_id, author.id, ProjectRole.PRODUCT_OWNER)
    requirement_id = create_requirement(client, collection, 'Архивное требование')
    requirement = f'{collection}/{requirement_id}'
    assert client.post(requirement + '/archive').status_code == 403
    assert (
        client.post(requirement + '/comments', json={'text': 'История обсуждения'}).status_code
        == 201
    )

    analyst = login_as('analyst', is_system_admin=False).user
    add_member(app, project_id, analyst.id, ProjectRole.ANALYST)
    proposal = client.get(requirement + '/proposals').json()[0]
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        round_ = uow.approvals.start_round(
            requirement_id,
            proposal['id'],
            proposal['head_revision_id'],
            ApprovalMode.ALL,
            [author],
            analyst,
        )
        uow.commit()

    response = client.post(requirement + '/archive')
    assert response.status_code == 200, response.text
    snapshot = response.json()
    archived_at = datetime.fromisoformat(snapshot['archived_at'])
    assert archived_at.utcoffset() == timedelta(0)
    assert datetime.fromisoformat(snapshot['archive_delete_at']) - archived_at == ARCHIVE_RETENTION
    assert snapshot['archived_by_user_id'] == analyst.id
    assert client.post(requirement + '/archive').json() == snapshot
    assert client.post(requirement + '/restore').status_code == 403
    assert client.delete(requirement).status_code == 403
    assert 'Восстановить' not in client.get(archive_page).text

    login_as('outsider', is_system_admin=False)
    assert client.get(archive_page).status_code == 404
    login_as('author', is_system_admin=False)
    items = client.get(collection + '/archive?limit=1')
    assert items.headers['X-Total-Count'] == '1'
    assert items.json() == [snapshot | {'can_restore': True}]
    assert client.get(collection + '/archive?offset=1').json() == []
    page = client.get(archive_page)
    assert page.status_code == 200
    assert 'Архивное требование' in page.text and 'Восстановить' in page.text
    assert 'Удалить навсегда' not in page.text
    assert client.get(collection + '?pending_decision=true').json() == []
    assert client.get(collection + '/summary').json()['pending_count'] == 0
    round_url = requirement + f'/approval-rounds/{round_.id}'
    assert client.post(round_url + '/decisions', json={'action': 'approve'}).status_code == 404
    assert (
        client.post(requirement + '/comments', json={'text': 'Скрытый комментарий'}).status_code
        == 404
    )

    restored = client.post(requirement + '/restore')
    assert restored.status_code == 200, restored.text
    assert restored.json()['archive_delete_at'] is None
    assert restored.json()['archived_by_user_id'] is None
    assert client.post(requirement + '/restore').status_code == 200
    assert client.get(requirement + '/proposals').json() == [proposal]
    assert client.get(round_url).json()['decisions'] == []
    assert client.get(collection + '/summary').json()['pending_count'] == 1
    assert len(client.get(requirement + '/comments').json()['items']) == 1
    assert [item['change_type'] for item in client.get(requirement + '/history').json()] == [
        'RESTORE',
        'ARCHIVE',
        'CREATE',
    ]

    lead = login_as('lead', is_system_admin=False).user
    add_member(app, project_id, lead.id, ProjectRole.LEAD_ANALYST)
    assert client.post(requirement + '/archive').status_code == 200
    login_as('administrator')
    assert 'Удалить навсегда' in client.get(archive_page).text
    assert client.post(requirement + '/restore').status_code == 200
    assert client.post(requirement + '/archive').status_code == 200
    assert client.delete(requirement).status_code == 200
    assert client.get(collection + '/archive').json() == []


def test_archive_hides_requirement_and_links_from_workspace_and_export(client, project):
    project_id = project['id']
    api = f'/api/projects/{project_id}'
    collection = api + '/requirements'
    hidden = create_requirement(client, collection, 'Hidden')
    visible = create_requirement(client, collection, 'Visible')
    link = client.post(
        api + '/links',
        json={'source_id': hidden, 'target_id': visible, 'link_type': 'Противоречит'},
    ).json()
    assert client.post(f'{collection}/{hidden}/archive').status_code == 200
    assert client.get(f'/project/{project_id}/requirements/{hidden}').status_code == 404
    assert [row['id'] for row in client.get(collection).json()] == [visible]
    assert client.get(f'{collection}/{visible}').json()['incoming_links'] == []
    assert client.delete(f'/api/links/{link["id"]}').status_code == 404
    assert client.get(api + '/graph?full=true').json()['links'] == []
    assert client.get(api + '/graph/search?search=Hidden').json() == []
    matrix = client.get(api + '/matrix/area').json()
    assert matrix['total'] == matrix['row_total'] == matrix['column_total'] == 1
    assert matrix['cells'] == {}
    with BytesIO(client.get(api + '/export/matrix').content) as exported:
        workbook = load_workbook(exported)
        try:
            assert list(workbook['Matrix'].values)[0] == (None, f'#{visible}')
        finally:
            workbook.close()
    assert client.post(f'{collection}/{hidden}/restore').status_code == 200
    assert client.get(api + '/graph?full=true').json()['links'] == [link]
    assert client.post(f'{collection}/{hidden}/archive').status_code == 200
    assert client.delete(api).status_code == 200


def test_cleanup_rechecks_candidates_and_cascades_at_exact_deadline(
    migrated_settings, monkeypatch, login_client
):
    upgrade_database(migrated_settings)
    app = create_app(migrated_settings)
    with TestClient(app) as client:
        actor = login_client(app, client).user
        project_id = client.post('/api/projects', json={'name': 'Lifecycle'}).json()['id']
        api = f'/api/projects/{project_id}'
        collection = api + '/requirements'
        surviving, restored, rearchived, expired, recent = [
            create_requirement(client, collection, title)
            for title in ['surviving', 'restored', 'rearchived', 'expired', 'recent']
        ]
        expiry = f'{collection}/{expired}'
        assert client.post(expiry + '/comments', json={'text': 'to purge'}).status_code == 201
        proposal = client.get(expiry + '/proposals').json()[0]
        for target in (surviving, expired):
            assert (
                client.post(
                    api + '/links',
                    json={'source_id': target, 'target_id': recent, 'link_type': 'Противоречит'},
                ).status_code
                == 201
            )
        factory = app.state.session_factory
        cutoff = datetime.now(UTC).replace(tzinfo=None) - ARCHIVE_RETENTION
        with SqlAlchemyUnitOfWork(factory) as uow:
            round_ = uow.approvals.start_round(
                expired,
                proposal['id'],
                proposal['head_revision_id'],
                ApprovalMode.ONE,
                [actor],
                actor,
            )
            uow.approvals.add_decision(round_.id, actor, ApprovalAction.RETURN, 'to purge')
            for requirement_id in (surviving, expired):
                uow.jira.add_binding(JiraBinding(requirement_id, '123', 'JIRA-1'))
            for requirement_id in (restored, rearchived, expired):
                uow.requirements.update(project_id, requirement_id, {'archived_at': cutoff})
            uow.requirements.update(
                project_id, recent, {'archived_at': cutoff + timedelta(microseconds=1)}
            )
            uow.commit()

        select_candidates = SqlAlchemyRequirementRepository.expired_archive_ids

        def restore_after_selection(repository, latest, limit):
            candidates = select_candidates(repository, latest, limit)
            assert set(candidates) == {restored, rearchived, expired}
            for requirement_id in (restored, rearchived):
                assert client.post(f'{collection}/{requirement_id}/restore').status_code == 200
            assert client.post(f'{collection}/{rearchived}/archive').status_code == 200
            return candidates

        with monkeypatch.context() as patch, SqlAlchemyUnitOfWork(factory) as uow:
            patch.setattr(
                SqlAlchemyRequirementRepository, 'expired_archive_ids', restore_after_selection
            )
            assert purge_archive_batch(uow, cutoff, 50) == 3
        assert client.get(f'{collection}/{restored}').status_code == 200
        assert client.post(expiry + '/restore').status_code == 404
        assert {row['id'] for row in client.get(collection + '/archive').json()} == {
            rearchived,
            recent,
        }
        with SqlAlchemyUnitOfWork(factory) as uow:
            assert uow.requirements.get(project_id, expired, include_archived=True) is None
            assert not uow.history.list(expired) and not uow.jira.bindings(expired)
            assert not uow.comments.page(expired, 50, None).items
            assert not uow.revisions.proposals(expired)
            assert uow.jira.bindings(surviving) == [JiraBinding(surviving, '123', 'JIRA-1')]
        with factory() as session:
            assert session.scalar(select(func.count()).select_from(ApprovalRoundRow)) == 0
            assert session.scalar(select(func.count()).select_from(ApprovalDecisionRow)) == 0
            assert session.scalar(select(func.count()).select_from(LinkRow)) == 1
            assert session.scalar(select(func.count()).select_from(LinkSlotRow)) == 2


def test_server_runs_archive_cleanup_in_background(migrated_settings, monkeypatch, login_client):
    upgrade_database(migrated_settings)
    monkeypatch.setattr(archive_cleanup, 'CLEANUP_INTERVAL_SECONDS', 0.05)
    app = create_app(migrated_settings)
    with TestClient(app) as client:
        login_client(app, client)
        project_id = client.post('/api/projects', json={'name': 'Background'}).json()['id']
        collection = f'/api/projects/{project_id}/requirements'
        requirement_id = create_requirement(client, collection, 'Expired')
        factory = app.state.session_factory
        with factory.begin() as session:
            session.execute(
                update(RequirementRow)
                .where(RequirementRow.id == requirement_id)
                .values(archived_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(days=8))
            )
        deadline = monotonic() + 3
        while monotonic() < deadline:
            with factory() as session:
                if session.get(RequirementRow, requirement_id) is None:
                    break
            sleep(0.02)
        else:
            raise AssertionError('The archive cleanup did not remove the expired requirement')


def test_cleanup_leaves_creation_of_sqlite_file_to_initialization(tmp_path, monkeypatch):
    filename = tmp_path / 'needs-initialization.sqlite'
    settings = Settings(_env_file=None, database_url=f'sqlite:///{filename.as_posix()}')
    checked = Event()
    purge = archive_cleanup._purge_batch

    def observe_batch(*args):
        result = purge(*args)
        checked.set()
        return result

    monkeypatch.setattr(archive_cleanup, 'CLEANUP_INTERVAL_SECONDS', 0.05)
    monkeypatch.setattr(archive_cleanup, '_purge_batch', observe_batch)
    with TestClient(create_app(settings)):
        assert checked.wait(timeout=3)
        assert not filename.exists()
