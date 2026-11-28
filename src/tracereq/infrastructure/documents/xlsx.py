"""Построчная запись узкого формата Matrix в XLSX, с полным владением временным файлом.

Пустые Excel-ячейки кодируются отсутствием <c> внутри явно заданной полной области.
В памяти остаются оси и одна строка, независимо от числа пустых пересечений.
"""

import re
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl.utils.cell import get_column_letter

from tracereq.domain.errors import InvalidInput
from tracereq.domain.matrix import MatrixSnapshot

MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PACKAGE_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
INVALID_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


class MatrixFile:
    def __init__(self) -> None:
        self._directory = TemporaryDirectory(prefix='tracereq-matrix-')
        self.path = Path(self._directory.name) / 'requirements_matrix.xlsx'

    def close(self) -> None:
        self._directory.cleanup()


def text_cell(reference: str, value: str) -> str:
    if INVALID_XML.search(value) or len(value.encode('utf-16-le')) // 2 > 32767:
        raise InvalidInput(
            'Название типа связи нельзя записать в ячейку XLSX: недопустимые символы или длина'
        )
    encoded = escape(value, {'\r': '&#13;'})
    return f'<c r="{reference}" t="inlineStr"><is><t xml:space="preserve">{encoded}</t></is></c>'


class XlsxExporter:
    def export_matrix(self, matrix: MatrixSnapshot) -> MatrixFile:
        count = len(matrix.axes)
        if count > 16383:
            raise InvalidInput(
                'Полная матрица превышает предел XLSX: 16383 требования плюс заголовок'
            )
        artifact = MatrixFile()
        try:
            columns = {axis.id: index + 2 for index, axis in enumerate(matrix.axes)}
            if len(columns) != count:
                raise ValueError('Duplicate matrix axis identifiers')
            with ZipFile(artifact.path, 'w', compression=ZIP_DEFLATED, compresslevel=6) as archive:
                archive.writestr(
                    '[Content_Types].xml',
                    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                    '<Default Extension="xml" ContentType="application/xml"/>'
                    '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                    '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                    '</Types>',
                )
                archive.writestr(
                    '_rels/.rels',
                    f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
                )
                archive.writestr(
                    'xl/workbook.xml',
                    f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets><sheet name="Matrix" sheetId="1" r:id="rId1"/></sheets></workbook>',
                )
                archive.writestr(
                    'xl/_rels/workbook.xml.rels',
                    f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
                )
                with archive.open('xl/worksheets/sheet1.xml', 'w', force_zip64=True) as sheet:
                    end = f'{get_column_letter(count + 1)}{count + 1}'
                    sheet.write(
                        (
                            f'<worksheet xmlns="{MAIN}"><dimension ref="A1:{end}"/>'
                            '<sheetViews><sheetView workbookViewId="0"><pane xSplit="1" ySplit="1" topLeftCell="B2" activePane="bottomRight" state="frozen"/></sheetView></sheetViews>'
                            f'<cols><col min="1" max="{count + 1}" width="14" customWidth="1"/></cols><sheetData>'
                        ).encode()
                    )
                    header = '<c r="A1"/>' + ''.join(
                        text_cell(f'{get_column_letter(index + 2)}1', f'#{axis.id}')
                        for index, axis in enumerate(matrix.axes)
                    )
                    sheet.write(f'<row r="1">{header}</row>'.encode())
                    for row_number, (axis, (source_id, outgoing)) in enumerate(
                        zip(matrix.axes, matrix.rows, strict=True), 2
                    ):
                        if source_id != axis.id or not outgoing.keys() <= columns.keys():
                            raise ValueError('Matrix rows do not match project axes')
                        values = {columns[target]: label for target, label in outgoing.items()}
                        values[columns[source_id]] = '-'
                        row = text_cell(f'A{row_number}', f'#{source_id}')
                        row += ''.join(
                            text_cell(f'{get_column_letter(column)}{row_number}', value)
                            for column, value in sorted(values.items())
                        )
                        sheet.write(f'<row r="{row_number}">{row}</row>'.encode())
                    sheet.write(b'</sheetData></worksheet>')
            return artifact
        except BaseException:
            artifact.close()
            raise
