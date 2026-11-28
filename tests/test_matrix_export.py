"""Сохранение полной области и ограниченной памяти построчного XLSX-экспорта."""

import asyncio
import tracemalloc
from io import BytesIO

import pytest
from openpyxl import load_workbook

from tracereq.domain.entities import Requirement, TraceabilityReport
from tracereq.domain.errors import InvalidInput
from tracereq.domain.matrix import MatrixAxis, MatrixSnapshot
from tracereq.infrastructure.documents import xlsx
from tracereq.infrastructure.documents.xlsx import XlsxExporter
from tracereq.web.routers.documents import MatrixFileResponse


def requirements(count):
    return [
        Requirement(
            id=i * 10,
            project_id=1,
            title=f'R{i}',
            description='',
            requirement_type='Type',
            status='Draft',
            priority='Medium',
            source='',
            author='',
            created_at=None,
            updated_at=None,
        )
        for i in range(1, count + 1)
    ]


def export_bytes(report):
    axes = tuple(MatrixAxis(item.id, item.title) for item in report.requirements)
    values = report.matrix()
    artifact = XlsxExporter().export_matrix(
        MatrixSnapshot(axes, ((axis.id, values.get(axis.id, {})) for axis in axes))
    )
    try:
        return artifact.path.read_bytes()
    finally:
        artifact.close()


def test_sparse_workbook_retains_all_axes_and_blank_intersections():
    report = TraceabilityReport(requirements(3), [])
    data = export_bytes(report)
    workbook = load_workbook(BytesIO(data))
    try:
        sheet = workbook['Matrix']
        assert sheet.freeze_panes == 'B2'
        assert (sheet.max_row, sheet.max_column) == (4, 4)
        assert list(sheet.values) == [
            (None, '#10', '#20', '#30'),
            ('#10', '-', None, None),
            ('#20', None, '-', None),
            ('#30', None, None, '-'),
        ]
    finally:
        workbook.close()


def test_matrix_label_stays_text_instead_of_formula():
    class UserLabelReport(TraceabilityReport):
        def matrix(self):
            return {10: {20: '=1+1'}}

    data = export_bytes(UserLabelReport(requirements(2), []))
    workbook = load_workbook(BytesIO(data))
    try:
        assert workbook['Matrix']['C2'].value == '=1+1'
        assert workbook['Matrix']['C2'].data_type == 's'
    finally:
        workbook.close()


def test_xml_text_roundtrips_without_normalizing_user_characters():
    label = ' <type> & =formula\r\n\t😀 '
    artifact = XlsxExporter().export_matrix(
        MatrixSnapshot((MatrixAxis(1, ''), MatrixAxis(2, '')), iter([(1, {2: label}), (2, {})]))
    )
    try:
        workbook = load_workbook(artifact.path)
        try:
            assert workbook['Matrix']['C2'].value == label
        finally:
            workbook.close()
    finally:
        artifact.close()


def test_one_million_logical_intersections_do_not_allocate_one_million_cells():
    report = TraceabilityReport(requirements(1000), [])
    tracemalloc.start()
    try:
        data = export_bytes(report)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 20 * 1024 * 1024
    workbook = load_workbook(BytesIO(data), read_only=True)
    try:
        sheet = workbook['Matrix']
        # The last row/column must exist even when all off-diagonal cells are blank.
        last = list(
            sheet.iter_rows(
                min_row=1001, max_row=1001, min_col=1001, max_col=1001, values_only=True
            )
        )
        assert last == [('-',)]
    finally:
        workbook.close()


@pytest.mark.parametrize('failure', ['iterator', 'xml', 'length', 'row-order'])
def test_failed_generation_removes_owned_directory(monkeypatch, failure):
    paths = []
    original = xlsx.MatrixFile

    def artifact_factory():
        artifact = original()
        paths.append(artifact.path)
        return artifact

    monkeypatch.setattr(xlsx, 'MatrixFile', artifact_factory)

    def rows():
        if failure == 'iterator':
            raise RuntimeError('Read interrupted')
        if failure == 'row-order':
            yield 99, {}
        else:
            yield 1, {2: '\x00' if failure == 'xml' else 'x' * 32768}
            yield 2, {}

    with pytest.raises((RuntimeError, InvalidInput, ValueError)):
        XlsxExporter().export_matrix(MatrixSnapshot((MatrixAxis(1, ''), MatrixAxis(2, '')), rows()))
    assert paths
    assert all(not path.parent.exists() for path in paths)


def test_xlsx_axis_limit_is_explicit():
    axes = tuple(MatrixAxis(i, '') for i in range(16384))
    with pytest.raises(InvalidInput, match='16383'):
        XlsxExporter().export_matrix(MatrixSnapshot(axes, iter(())))


def test_response_failure_removes_completed_file():
    artifact = XlsxExporter().export_matrix(MatrixSnapshot((), iter(())))
    response = MatrixFileResponse(artifact)

    async def receive():
        await asyncio.Event().wait()
        return {'type': 'http.disconnect'}

    async def send(message):
        if message['type'] == 'http.response.body':
            raise OSError('Client disconnected')

    with pytest.raises(OSError, match='Client disconnected'):
        asyncio.run(response({'type': 'http', 'method': 'GET', 'headers': []}, receive, send))
    assert not artifact.path.parent.exists()
