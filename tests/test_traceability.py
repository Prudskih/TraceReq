"""Проектные типы, единственность связей, симметрия, области и снимок экспорта."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select

from tracereq.infrastructure.documents.xlsx import XlsxExporter
from tracereq.infrastructure.persistence.matrix import matrix_area
from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.infrastructure.persistence.models import LinkRow, LinkSlotRow
from tracereq.infrastructure.persistence.uow import SqlAlchemyUnitOfWork
from tracereq.web.app import create_app


@pytest.fixture
def trace(migrated_settings, login_client):
    upgrade_database(migrated_settings)
    app = create_app(migrated_settings)
    with TestClient(app) as client:

        def login(name='admin'):
            return login_client(app, client, name, is_system_admin=name == 'admin')

        login()
        project = client.post('/api/projects', json={'name': 'Traceability'}).json()
        base = f'/api/projects/{project["id"]}'
        reqs = [
            client.post(
                base + '/requirements',
                json={'title': f'R{i}', 'requirement_type': 'Бизнес-требование'},
            ).json()
            for i in range(4)
        ]

        def link(source=0, target=1, type_='Зависит от', type_id=None):
            data = {'source_id': reqs[source]['id'], 'target_id': reqs[target]['id']}
            data.update({'link_type_id': type_id} if type_id is not None else {'link_type': type_})
            return client.post(base + '/links', json=data)

        yield SimpleNamespace(
            app=app, client=client, login=login, base=base, reqs=reqs, link=link, project=project
        )


def test_one_relation_per_direction_and_symmetric_relation_occupies_both(trace):
    f = trace
    forward = f.link()
    assert forward.status_code == 201
    assert f.link(type_='Реализует').status_code == 409
    occupied = f.link(type_='Реализует').json()['error']
    assert f'#{forward.json()["id"]}' in occupied and 'Зависит от' in occupied
    reverse = f.link(1, 0)
    assert reverse.status_code == 201
    assert f.link(type_='Противоречит').status_code == 409
    for link in (forward, reverse):
        assert f.client.delete(f'/api/links/{link.json()["id"]}').status_code == 200
    symmetric = f.link(1, 0, 'Противоречит')
    assert symmetric.status_code == 201
    assert symmetric.json()['source_requirement_id'] == f.reqs[0]['id']
    assert symmetric.json()['is_symmetric'] is True
    assert f.link().status_code == 409
    assert f.link(1, 0, 'Противоречит').status_code == 409
    with f.app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(LinkRow)) == 1
        assert session.scalar(select(func.count()).select_from(LinkSlotRow)) == 2


def test_custom_catalog_rename_disable_and_project_scoping(trace):
    f = trace
    types = f.base + '/catalogs/link_type'
    created = f.client.post(types, json={'name': '=Custom & <type>'})
    assert created.status_code == 201
    entry = created.json()
    link = f.link(type_id=entry['id'])
    assert link.status_code == 201 and link.json()['is_symmetric'] is False
    assert (
        f.client.put(
            types + f'/{entry["id"]}', json={'name': 'Renamed', 'is_active': False}
        ).status_code
        == 200
    )
    assert (
        f.client.get(f.base + '/matrix').json()['matrix'][str(f.reqs[0]['id'])][
            str(f.reqs[1]['id'])
        ]
        == 'Renamed'
    )
    assert f.link(2, 3, type_id=entry['id']).status_code == 400
    other = f.client.post('/api/projects', json={'name': 'Other trace'}).json()['id']
    other_type = f.client.post(
        f'/api/projects/{other}/catalogs/link_type', json={'name': 'Other'}
    ).json()
    assert f.link(2, 3, type_id=other_type['id']).status_code == 400
    assert f.client.get(f.base + '/matrix').json()['links'][0]['id'] == link.json()['id']


def test_symmetric_type_rename_preserves_both_matrix_positions(trace):
    f = trace
    link = f.link(type_='Противоречит').json()
    assert (
        f.client.put(
            f.base + f'/catalogs/link_type/{link["link_type_id"]}',
            json={'name': 'Conflict', 'is_active': False},
        ).status_code
        == 200
    )
    matrix = f.client.get(f.base + '/matrix').json()['matrix']
    a, b = (str(req['id']) for req in f.reqs[:2])
    assert matrix[a][b] == matrix[b][a] == 'Conflict'
    assert f.client.get(f.base + '/matrix').json()['links'][0]['is_symmetric'] is True


def test_area_is_bounded_includes_empty_axes_and_ignores_grid_filters(trace):
    f = trace
    assert f.link(type_='Противоречит').status_code == 201
    a, b = (req['id'] for req in f.reqs[:2])
    first = f.client.get(f.base + '/matrix/area?size=1&column_offset=1&search=missing').json()
    assert first['total'] == 4
    assert first['rows'][0]['id'] == a and first['columns'][0]['id'] == b
    assert first['cells'] == {str(a): {str(b): 'Противоречит'}}
    reverse = f.client.get(f.base + '/matrix/area?size=1&row_offset=1').json()
    assert reverse['cells'] == {str(b): {str(a): 'Противоречит'}}
    empty = f.client.get(f.base + '/matrix/area?size=2&row_offset=2&column_offset=2').json()
    assert len(empty['rows']) == len(empty['columns']) == 2 and empty['cells'] == {}
    assert f.client.get(f.base + '/matrix/area?size=101').status_code == 422


def test_area_reuses_only_matching_counts_and_pages_within_one_snapshot(trace):
    f = trace
    assert f.link(type_='Противоречит').status_code == 201
    factory = f.app.state.session_factory
    engine = factory.kw['bind']
    first, second = f.reqs[:2]
    type_id = first['requirement_type_id']
    queries = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith('SELECT'):
            queries.append(statement)

    def read(expected, column_offset=0, **filters):
        queries.clear()
        event.listen(engine, 'before_cursor_execute', capture)
        try:
            area = matrix_area(factory, f.project['id'], 0, column_offset, 1, **filters)
        finally:
            event.remove(engine, 'before_cursor_execute', capture)
        assert len(queries) == expected, queries
        return area

    initial = read(3)
    assert initial.rows == initial.columns
    assert initial.total == initial.row_total == initial.column_total == 4
    shifted = read(4, column_offset=1)
    assert shifted.cells == {first['id']: {second['id']: 'Противоречит'}}
    assert len(shifted.links) == 1
    grouped = read(4, row_type_id=type_id, column_type_id=type_id, group_by_type=True)
    assert grouped.rows == grouped.columns
    assert grouped.row_total == grouped.column_total == 4
    assert f.client.post(f.base + f'/requirements/{second["id"]}/archive').status_code == 200
    other = f.client.post(
        f.base + '/requirements',
        json={'title': 'Other type', 'requirement_type': 'Функциональное требование'},
    ).json()
    filtered = read(6, row_type_id=type_id, column_type_id=other['requirement_type_id'])
    assert (filtered.total, filtered.row_total, filtered.column_total) == (4, 3, 1)
    assert filtered.rows[0].id == first['id'] and filtered.columns[0].id == other['id']
    assert not filtered.links and not filtered.cells
    empty = read(3, column_offset=4)
    assert empty.row_total == empty.column_total == 4 and not empty.columns


def test_export_file_deleted_after_http_response(trace):
    f = trace
    paths = []

    class RecordingExporter(XlsxExporter):
        def export_matrix(self, matrix):
            artifact = super().export_matrix(matrix)
            paths.append(artifact.path)
            return artifact

    f.app.state.report_exporter = RecordingExporter()
    assert f.client.get(f.base + '/export/matrix?search=missing').status_code == 200
    assert paths and all(not path.exists() and not path.parent.exists() for path in paths)


def test_export_and_area_work_with_one_connection_pool(trace):
    f = trace
    factory = f.app.state.session_factory
    original = factory.kw['bind']
    engine = create_engine(
        original.url,
        pool_size=1,
        max_overflow=0,
        pool_timeout=1,
        connect_args={'check_same_thread': False} if original.dialect.name == 'sqlite' else {},
    )
    factory.configure(bind=engine)
    try:
        assert f.client.get(f.base + '/matrix/area').status_code == 200
        assert f.client.get(f.base + '/export/matrix').status_code == 200
        assert engine.pool.checkedout() == 0
    finally:
        factory.configure(bind=original)
        engine.dispose()


def test_catalog_permissions_and_removed_endpoints(trace, login_client):
    f = trace
    for name, roles in [('analyst', ['analyst']), ('lead', ['lead_analyst']), ('viewer', [])]:
        user = f.login(name).user
        f.login()
        assert f.client.post(f.base + '/members', json={'user_id': user.id}).status_code == 201
        assert (
            f.client.put(f.base + f'/members/{user.id}/roles', json={'roles': roles}).status_code
            == 200
        )
        f.login(name)
        assert f.client.get(f.base + '/catalogs/link_type').status_code == 200
        assert f.client.post(f.base + '/catalogs/link_type', json={'name': name}).status_code == (
            201 if name == 'lead' else 403
        )
        assert f.client.get(f.base + '/export/matrix').status_code == (
            403 if name == 'viewer' else 200
        )
        assert f.client.get(f.base + '/export').status_code == 404
        assert f.client.post(f.base + '/requirements/import/docx').status_code == 404
    f.login('outsider')
    assert f.client.get(f.base + '/matrix/area').status_code == 404


def test_concurrent_link_creation_preserves_uniqueness(trace, login_client):
    f = trace
    with TestClient(f.app) as first, TestClient(f.app) as second:
        for client in (first, second):
            login_client(f.app, client)
        barrier = Barrier(2)

        def create(pair):
            client, type_ = pair
            barrier.wait(timeout=10)
            return client.post(
                f.base + '/links',
                json={
                    'source_id': f.reqs[0]['id'],
                    'target_id': f.reqs[1]['id'],
                    'link_type': type_,
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(create, [(first, 'Реализует'), (second, 'Зависит от')]))
        assert sorted(response.status_code for response in result) == [201, 409]
    with f.app.state.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(LinkRow)) == 1


def test_export_snapshot_keeps_old_label_during_concurrent_rename(trace):
    f = trace
    link = f.link().json()
    engine = f.app.state.session_factory.kw['bind']
    reached = Event()

    def before_execute(conn, cursor, statement, parameters, context, executemany):
        if statement.lower().startswith('update link_type_entries'):
            reached.set()

    event.listen(engine, 'before_cursor_execute', before_execute)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with SqlAlchemyUnitOfWork(f.app.state.session_factory) as uow:
                with uow.matrix_snapshot(f.project['id']) as snapshot:
                    future = pool.submit(
                        f.client.put,
                        f.base + f'/catalogs/link_type/{link["link_type_id"]}',
                        json={'name': 'Changed concurrently'},
                    )
                    assert reached.wait(timeout=10)
                    if engine.dialect.name == 'postgresql':
                        assert future.result(timeout=10).status_code == 200
                    rows = dict(snapshot.rows)
                    assert rows[f.reqs[0]['id']][f.reqs[1]['id']] == 'Зависит от'
            assert future.result(timeout=10).status_code == 200
        assert (
            f.client.get(f.base + '/matrix').json()['matrix'][str(f.reqs[0]['id'])][
                str(f.reqs[1]['id'])
            ]
            == 'Changed concurrently'
        )
    finally:
        event.remove(engine, 'before_cursor_execute', before_execute)
