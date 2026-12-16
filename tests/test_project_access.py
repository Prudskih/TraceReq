"""Проверки прав через API и прикладные сервисы на обеих поддерживаемых СУБД."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tracereq.application.authorization import AuthorizationService
from tracereq.application.commands import UpdateRequirement
from tracereq.application.requirements import RequirementService
from tracereq.domain.access import ProjectRole
from tracereq.domain.errors import Forbidden, NotFound
from tracereq.infrastructure.persistence.access import SqlAlchemyMembershipRepository
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.models import MembershipRoleRow, MembershipRow
from tracereq.infrastructure.persistence.projects import SqlAlchemyProjectRepository
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.web.app import create_app


@pytest.fixture
def access_env(migrated_settings, login_client):
    upgrade_database(migrated_settings)
    app = create_app(migrated_settings)
    with TestClient(app) as client:

        def sign_in(name, admin=False):
            return login_client(app, client, username=name, is_system_admin=admin)

        admin = sign_in('administrator', True)
        project = client.post('/api/projects', json={'name': 'Private project'}).json()
        prefix = f'/api/projects/{project["id"]}'
        first = client.post(
            prefix + '/requirements',
            json={'title': 'First', 'requirement_type': 'Бизнес-требование'},
        ).json()
        second = client.post(
            prefix + '/requirements',
            json={'title': 'Second', 'requirement_type': 'Бизнес-требование'},
        ).json()
        link = client.post(
            prefix + '/links',
            json={'source_id': first['id'], 'target_id': second['id'], 'link_type': 'Зависит от'},
        ).json()

        def add(name, roles=()):
            user = sign_in(name)
            sign_in('administrator', True)
            assert (
                client.post(prefix + '/members', json={'user_id': user.user.id}).status_code == 201
            )
            if roles:
                assert (
                    client.put(
                        prefix + f'/members/{user.user.id}/roles', json={'roles': list(roles)}
                    ).status_code
                    == 200
                )
            return user

        yield app, client, sign_in, add, project, first, link, admin


def test_nonmember_cannot_discover_project_or_access_any_subject_operation(access_env):
    app, client, sign_in, add, project, requirement, link, admin = access_env
    sign_in('outsider')
    assert client.get('/api/projects').json() == []
    prefix = f'/api/projects/{project["id"]}'
    target = prefix + f'/requirements/{requirement["id"]}'
    for path in [
        prefix + '/requirements',
        target,
        target + '/history',
        prefix + '/matrix',
        prefix + '/export/matrix',
        prefix + '/members',
        prefix + '/member-candidates',
        f'/project/{project["id"]}',
        f'/project/{project["id"]}/members',
    ]:
        assert client.get(path).status_code == 404, path
    assert client.put(target, json={'title': 'Hacked'}).status_code == 404
    assert client.delete(target).status_code == 404
    assert client.delete(f'/api/links/{link["id"]}').status_code == 404
    assert (
        client.post(
            prefix + '/requirements',
            json={'title': 'Hacked', 'requirement_type': 'Бизнес-требование'},
        ).status_code
        == 404
    )


@pytest.mark.parametrize('role', [None, *ProjectRole])
def test_role_permissions_on_current_operations(access_env, role):
    app, client, sign_in, add, project, requirement, link, admin = access_env
    add('participant', [role] if role else [])
    sign_in('participant')
    prefix = f'/api/projects/{project["id"]}'
    target = prefix + f'/requirements/{requirement["id"]}'
    assert len(client.get(prefix + '/requirements').json()) == 2
    assert client.get(target).status_code == 200
    assert client.get(target + '/history').status_code == 200
    assert client.get(prefix + '/matrix').status_code == 200
    analyst = role in {ProjectRole.ANALYST, ProjectRole.LEAD_ANALYST}
    owner = role == ProjectRole.PRODUCT_OWNER
    created = client.post(
        prefix + '/requirements',
        json={'title': 'Allowed?', 'requirement_type': 'Бизнес-требование'},
    )
    assert created.status_code == (
        201 if analyst or owner or role == ProjectRole.EXTERNAL_STAKEHOLDER else 403
    )
    head = client.get(target + '/proposals').json()[0]['head_revision_id']
    assert client.put(
        target, json={'title': 'Updated', 'expected_revision_id': head}
    ).status_code == (200 if analyst else 403)
    assert client.delete(target).status_code == 403
    assert client.get(prefix + '/export/matrix').status_code == (200 if analyst else 403)
    assert client.get(prefix + '/export').status_code == 404
    second_id = next(
        item['id']
        for item in client.get(prefix + '/requirements').json()
        if item['id'] != requirement['id']
    )
    if analyst:
        assert client.delete(f'/api/links/{link["id"]}').status_code == 200
    assert client.post(
        prefix + '/links',
        json={
            'source_id': requirement['id'],
            'target_id': second_id,
            'link_type': 'Зависит от',
        },
    ).status_code == (201 if analyst else 403)
    new_link = client.get(target).json()['outgoing_links'][0]
    assert client.delete(f'/api/links/{new_link["id"]}').status_code == (200 if analyst else 403)
    assert client.put(prefix, json={'description': 'Updated'}).status_code == (
        200 if owner else 403
    )
    assert client.delete(prefix).status_code == 403
    assert client.get(prefix + '/members').status_code == (200 if owner else 403)
    assert (
        client.post('/api/projects', json={'name': 'No implicit creation grant'}).status_code == 403
    )
    assert client.get('/api/users').status_code == 403
    assert client.get('/administration/users').status_code == 403


def test_owner_adds_roleless_member_but_cannot_assign_roles_or_creation_grants(access_env):
    app, client, sign_in, add, project, requirement, link, admin = access_env
    add('owner', [ProjectRole.PRODUCT_OWNER])
    candidate = sign_in('candidate')
    sign_in('owner')
    prefix = f'/api/projects/{project["id"]}'
    assert (
        client.post(
            prefix + '/members', json={'user_id': candidate.user.id, 'roles': ['analyst']}
        ).status_code
        == 403
    )
    assert all(
        item['user']['id'] != candidate.user.id for item in client.get(prefix + '/members').json()
    )
    assert client.post(prefix + '/members', json={'user_id': candidate.user.id}).status_code == 201
    roster = client.get(prefix + '/members').json()
    assert next(item for item in roster if item['user']['id'] == candidate.user.id)['roles'] == []
    assert (
        client.put(
            prefix + f'/members/{candidate.user.id}/roles', json={'roles': ['analyst']}
        ).status_code
        == 403
    )
    assert (
        client.put(
            f'/api/users/{candidate.user.id}/project-creation', json={'allowed': True}
        ).status_code
        == 403
    )
    sign_in('candidate')
    assert client.get(prefix + '/requirements').status_code == 200
    assert (
        client.put(prefix + f'/requirements/{requirement["id"]}', json={'title': 'No'}).status_code
        == 403
    )


def test_creation_grant_is_separate_and_does_not_assign_product_owner(access_env):
    app, client, sign_in, add, project, requirement, link, admin = access_env
    user = sign_in('creator')
    sign_in('administrator', True)
    grant_url = f'/api/users/{user.user.id}/project-creation'
    assert client.put(grant_url, json={'allowed': True}).status_code == 200
    sign_in('creator')
    assert client.get('/api/access').json()['can_create_projects'] is True
    created = client.post('/api/projects', json={'name': 'Created separately'})
    assert created.status_code == 201
    new_id = created.json()['id']
    assert 'manage_members' not in created.json()['permissions']
    assert {p['id'] for p in client.get('/api/projects').json()} == {new_id}
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        assert uow.memberships.get(new_id, user.user.id).roles == frozenset()
    sign_in('administrator', True)
    assert client.put(grant_url, json={'allowed': False}).status_code == 200
    sign_in('creator')
    assert client.post('/api/projects', json={'name': 'Revoked'}).status_code == 403
    assert client.get(f'/api/projects/{new_id}/requirements').status_code == 200


def test_combined_roles_multiple_owners_and_immediate_member_removal(access_env):
    app, client, sign_in, add, project, requirement, link, admin = access_env
    add('owner', [ProjectRole.PRODUCT_OWNER])
    combined = add('combined', [ProjectRole.PRODUCT_OWNER, ProjectRole.ANALYST])
    principal = sign_in('combined')
    req_url = f'/api/projects/{project["id"]}/requirements/{requirement["id"]}'
    head = client.get(req_url + '/proposals').json()[0]['head_revision_id']
    prefix = f'/api/projects/{project["id"]}'
    assert client.get(prefix + '/members').status_code == 200
    assert (
        client.put(
            prefix + f'/requirements/{requirement["id"]}',
            json={'title': 'Combined', 'expected_revision_id': head},
        ).status_code
        == 200
    )
    sign_in('owner')
    assert client.delete(prefix + f'/members/{combined.user.id}').status_code == 200
    # Reuse the previous authenticated session: removal takes effect without a new login.
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        service = RequirementService(uow, AuthorizationService(uow, principal))

        with pytest.raises(NotFound):
            service.get(project['id'], requirement['id'])
    assert client.post(prefix + '/members', json={'user_id': combined.user.id}).status_code == 201
    assert (
        next(
            m for m in client.get(prefix + '/members').json() if m['user']['id'] == combined.user.id
        )['roles']
        == []
    )


def test_same_user_has_independent_roles_in_different_projects(access_env):
    app, client, sign_in, add, project, requirement, link, admin = access_env
    user = add('participant', [ProjectRole.ANALYST])
    other = client.post('/api/projects', json={'name': 'Other project'}).json()
    prefix = f'/api/projects/{other["id"]}'
    other_req = client.post(
        prefix + '/requirements', json={'title': 'Other', 'requirement_type': 'Бизнес-требование'}
    ).json()
    assert client.post(prefix + '/members', json={'user_id': user.user.id}).status_code == 201
    assert (
        client.put(
            prefix + f'/members/{user.user.id}/roles', json={'roles': ['team_member']}
        ).status_code
        == 200
    )
    sign_in('participant')
    head = client.get(
        f'/api/projects/{project["id"]}/requirements/{requirement["id"]}/proposals'
    ).json()[0]['head_revision_id']
    assert (
        client.put(
            f'/api/projects/{project["id"]}/requirements/{requirement["id"]}',
            json={'title': 'Allowed', 'expected_revision_id': head},
        ).status_code
        == 200
    )
    assert (
        client.put(
            prefix + f'/requirements/{other_req["id"]}', json={'title': 'Forbidden'}
        ).status_code
        == 403
    )
    assert client.get(prefix + '/requirements').status_code == 200


def test_project_list_uses_one_membership_read_for_roles_and_permissions(access_env, monkeypatch):
    _, client, sign_in, add, project, *_ = access_env
    member = add('participant', [ProjectRole.ANALYST])
    other = client.post('/api/projects', json={'name': 'Roleless'}).json()
    assert (
        client.post(
            f'/api/projects/{other["id"]}/members', json={'user_id': member.user.id}
        ).status_code
        == 201
    )
    sign_in('participant')
    reads = []
    original = SqlAlchemyMembershipRepository.list_for_user

    def read_then_revoke(repository, user_id):
        reads.append(user_id)
        # Simulate a different membership set on the next read.
        return original(repository, user_id) if len(reads) == 1 else []

    monkeypatch.setattr(SqlAlchemyMembershipRepository, 'list_for_user', read_then_revoke)
    listed = {item['id']: item for item in client.get('/api/projects').json()}
    assert reads == [member.user.id]
    assert listed[project['id']]['roles'] == ['analyst']
    assert 'edit_requirement' in listed[project['id']]['permissions']
    assert listed[other['id']]['roles'] == ['team_member']
    assert 'edit_requirement' not in listed[other['id']]['permissions']
    assert client.get('/api/projects').json() == []


def test_project_removed_between_listing_and_access_read_is_omitted(access_env, monkeypatch):
    _, client, sign_in, _, project, *_ = access_env
    sign_in('outsider')
    monkeypatch.setattr(
        SqlAlchemyProjectRepository,
        'list_for_member',
        lambda repository, user_id: [repository.get(project['id'])],
    )
    assert client.get('/api/projects').json() == []


def test_permissions_are_enforced_in_application_service_without_http(access_env):
    app, client, sign_in, add, project, requirement, link, admin = access_env
    add('viewer')
    principal = sign_in('viewer')
    with SqlAlchemyUnitOfWork(app.state.session_factory) as uow:
        service = RequirementService(uow, AuthorizationService(uow, principal))
        with pytest.raises(Forbidden):
            service.update(project['id'], requirement['id'], UpdateRequirement(title='Bypass'))


def test_admin_master_access_without_membership_and_project_delete_cleans_roles(access_env):
    app, client, sign_in, add, project, requirement, link, admin = access_env
    owner = add('owner', [ProjectRole.PRODUCT_OWNER])
    prefix = f'/api/projects/{project["id"]}'
    assert client.delete(prefix + f'/members/{admin.user.id}').status_code == 200
    listed = client.get('/api/projects').json()
    assert listed[0]['roles'] == []
    assert 'delete_project' in listed[0]['permissions']
    assert client.get(prefix + '/requirements').status_code == 200
    assert (
        client.put(
            prefix + f'/members/{owner.user.id}/roles', json={'roles': ['lead_analyst']}
        ).status_code
        == 200
    )
    assert client.delete(prefix).status_code == 200
    with app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(MembershipRow)) == 0
        assert session.scalar(select(func.count()).select_from(MembershipRoleRow)) == 0


def test_invalid_roles_and_unregistered_members_do_not_change_access(access_env):
    app, client, sign_in, add, project, requirement, link, admin = access_env
    member = add('member', [ProjectRole.ANALYST])
    prefix = f'/api/projects/{project["id"]}'
    role_url = prefix + f'/members/{member.user.id}/roles'
    assert client.put(role_url, json={'roles': ['system_admin']}).status_code == 422
    assert (
        client.put(role_url, json={'roles': ['team_member'], 'is_system_admin': True}).status_code
        == 422
    )
    assert client.post(prefix + '/members', json={'user_id': 999999}).status_code == 404
    roster = client.get(prefix + '/members').json()
    assert next(item for item in roster if item['user']['id'] == member.user.id)['roles'] == [
        'analyst'
    ]
    assert (
        client.put(
            f'/api/users/{member.user.id}/project-creation', json={'allowed': 'true'}
        ).status_code
        == 422
    )
