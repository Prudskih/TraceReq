from io import BytesIO

from openpyxl import load_workbook
from sqlalchemy import update

from tracereq.infrastructure.persistence.models import RequirementRow


def test_matrix_axes_filters_labels_and_symmetric_metadata(client, project, requirement_factory):
    first = requirement_factory(title='Business A')
    second = requirement_factory(title='Functional', requirement_type='Функциональное требование')
    third = requirement_factory(title='Business B')
    base = f'/api/projects/{project["id"]}'
    link = client.post(
        base + '/links',
        json={'source_id': second['id'], 'target_id': first['id'], 'link_type': 'Противоречит'},
    ).json()
    client.put(
        base + f'/catalogs/link_type/{link["link_type_id"]}',
        json={'name': 'Совместимо', 'short_label': 'СВ', 'is_active': False},
    )
    grouped = client.get(base + '/matrix/area', params={'group_by_type': True}).json()
    assert [row['id'] for row in grouped['rows']] == [first['id'], third['id'], second['id']]
    assert grouped['rows'][0]['short_label'] == 'БТ'
    filtered = client.get(
        base + '/matrix/area',
        params={
            'row_type_id': second['requirement_type_id'],
            'column_type_id': first['requirement_type_id'],
            'group_by_type': True,
            'size': 50,
        },
    ).json()
    assert filtered['total'] == 3 and filtered['row_total'] == 1 and filtered['column_total'] == 2
    assert [row['id'] for row in filtered['rows']] == [second['id']]
    assert filtered['cells'][str(second['id'])][str(first['id'])] == 'Совместимо'
    assert filtered['links'][0]['id'] == link['id']
    assert filtered['links'][0]['short_label'] == 'СВ'
    assert filtered['links'][0]['is_symmetric'] is True
    response = client.get(
        base + '/export/matrix', params={'row_type_id': second['requirement_type_id']}
    )
    workbook = load_workbook(BytesIO(response.content))
    try:
        sheet = workbook['Matrix']
        assert (sheet.max_row, sheet.max_column) == (4, 4)
        assert list(sheet.values)[0] == (
            None,
            f'#{first["id"]}',
            f'#{second["id"]}',
            f'#{third["id"]}',
        )
    finally:
        workbook.close()


def test_local_graph_is_one_hop_and_full_graph_includes_isolated_nodes(
    client, project, requirement_factory
):
    reqs = [
        requirement_factory(title=f'Node {i}', description='Large private text') for i in range(4)
    ]
    base = f'/api/projects/{project["id"]}'
    for source, target in [(0, 1), (1, 2)]:
        assert (
            client.post(
                base + '/links',
                json={
                    'source_id': reqs[source]['id'],
                    'target_id': reqs[target]['id'],
                    'link_type': 'Зависит от',
                },
            ).status_code
            == 201
        )
    local = client.get(base + '/graph', params={'requirement_id': reqs[0]['id']}).json()
    assert {item['id'] for item in local['requirements']} == {reqs[0]['id'], reqs[1]['id']}
    assert len(local['links']) == 1
    assert 'description' not in local['requirements'][0]
    description = client.get(base + f'/graph/requirements/{reqs[0]["id"]}').json()
    assert description['description'] == 'Large private text'
    assert 'outgoing_links' not in description and 'incoming_links' not in description
    expanded = client.get(base + '/graph', params={'requirement_id': reqs[1]['id']}).json()
    assert len(expanded['requirements']) == 3
    full = client.get(base + '/graph?full=true').json()
    assert len(full['requirements']) == 4 and len(full['links']) == 2
    result = client.get(base + '/graph/search', params={'search': f'#{reqs[2]["id"]}'}).json()
    assert [item['id'] for item in result] == [reqs[2]['id']]
    assert client.get(base + '/graph/search?search=private').json() == []


def test_graph_retains_legacy_default_status(app, client, project, requirement_factory):
    requirement = requirement_factory()
    with app.state.session_factory.kw['bind'].begin() as connection:
        connection.execute(
            update(RequirementRow)
            .where(RequirementRow.id == requirement['id'])
            .values(status=None, status_id=None)
        )
    response = client.get(f'/api/projects/{project["id"]}/graph?full=true')
    assert response.status_code == 200, response.text
    assert response.json()['requirements'][0]['status'] == 'Черновик'


def test_matrix_area_pages_are_bounded_and_independent(client, project, requirement_factory):
    requirements = [requirement_factory(title=f'Row {index}') for index in range(61)]
    base = f'/api/projects/{project["id"]}/matrix/area'
    first = client.get(base, params={'size': 50, 'group_by_type': True}).json()
    assert len(first['rows']) == len(first['columns']) == 50
    assert first['row_total'] == first['column_total'] == 61
    next_rows = client.get(
        base, params={'size': 50, 'row_offset': 50, 'group_by_type': True}
    ).json()
    assert len(next_rows['rows']) == 11 and len(next_rows['columns']) == 50
    assert next_rows['rows'][0]['id'] == requirements[50]['id']
    assert next_rows['columns'][0]['id'] == requirements[0]['id']
    assert next_rows['cells'] == {}  # Empty intersections need no dense server payload.


def test_graph_and_filtered_matrix_respect_project_boundary(
    client, project, requirement_factory, login_as
):
    requirement = requirement_factory()
    other = client.post('/api/projects', json={'name': 'Other'}).json()
    assert (
        client.get(
            f'/api/projects/{other["id"]}/graph?requirement_id={requirement["id"]}'
        ).status_code
        == 404
    )
    page = client.get(f'/project/{project["id"]}/graph')
    assert page.status_code == 200 and 'window.FULL_GRAPH_PAGE = true' in page.text
    login_as('outsider', is_system_admin=False)
    for path in [
        '/graph',
        '/graph?full=true',
        '/graph/search?search=Node',
        f'/graph/requirements/{requirement["id"]}',
        '/matrix/area?group_by_type=true',
    ]:
        assert client.get(f'/api/projects/{project["id"]}' + path).status_code == 404
    assert client.get(f'/project/{project["id"]}/graph').status_code == 404
