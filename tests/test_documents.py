from io import BytesIO

import pytest
from openpyxl import load_workbook


@pytest.mark.parametrize('path,method', [('/export', 'get'), ('/requirements/import/docx', 'post')])
def test_removed_import_and_extra_export_are_not_available(client, project, path, method):
    assert getattr(client, method)(f'/api/projects/{project["id"]}' + path).status_code == 404


def test_matrix_xlsx_contains_full_project_and_symmetric_relation(
    client, project, requirement_factory
):
    first = requirement_factory(title='=1+1')
    second = requirement_factory(title='Other')
    base = f'/api/projects/{project["id"]}'
    response = client.post(
        base + '/links',
        json={'source_id': second['id'], 'target_id': first['id'], 'link_type': 'Противоречит'},
    )
    assert response.status_code == 201, response.text
    data = client.get(base + '/export/matrix')
    assert data.status_code == 200, data.text if data.status_code != 200 else ''
    workbook = load_workbook(BytesIO(data.content))
    try:
        assert workbook.sheetnames == ['Matrix']
        assert list(workbook['Matrix'].values) == [
            (None, f'#{first["id"]}', f'#{second["id"]}'),
            (f'#{first["id"]}', '-', 'Противоречит'),
            (f'#{second["id"]}', 'Противоречит', '-'),
        ]
    finally:
        workbook.close()


def test_empty_project_matrix_export(client, project):
    response = client.get(f'/api/projects/{project["id"]}/export/matrix')
    assert response.status_code == 200
    workbook = load_workbook(BytesIO(response.content))
    workbook.close()
