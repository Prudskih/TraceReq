"""Воспроизводимый замер адаптера XLSX; без БД, сети и оставленных файлов."""

import json
import platform
import time
import tracemalloc
from xml.etree.ElementTree import iterparse
from zipfile import ZipFile

from tracereq.domain.matrix import MatrixAxis, MatrixSnapshot
from tracereq.infrastructure.documents.xlsx import XlsxExporter


def measure(count: int, dense: bool) -> dict:
    axes = tuple(MatrixAxis(index, '') for index in range(1, count + 1))

    def rows():
        for axis in axes:
            values = (
                {target.id: 'Зависит от' for target in axes if target.id != axis.id}
                if dense
                else {axis.id % count + 1: 'Зависит от'}
            )
            yield axis.id, values

    tracemalloc.start()
    started = time.perf_counter()
    artifact = XlsxExporter().export_matrix(MatrixSnapshot(axes, rows()))
    seconds = time.perf_counter() - started
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    try:
        with ZipFile(artifact.path) as archive, archive.open('xl/worksheets/sheet1.xml') as xml:
            cells = 0
            row_count = 0
            dimension = None
            for _, element in iterparse(xml, events=('end',)):
                tag = element.tag.rsplit('}', 1)[-1]
                if tag == 'dimension':
                    dimension = element.attrib['ref']
                elif tag == 'c':
                    cells += 1
                elif tag == 'row':
                    row_count += 1
                element.clear()
        assert row_count == count + 1
        expected = count * count + 2 * count + 1 if dense else 4 * count + 1
        assert cells == expected
        return {
            'requirements': count,
            'density': 'dense' if dense else 'one_directed_link_per_row',
            'logical_intersections': count * count,
            'worksheet_dimension': dimension,
            'physical_cells_including_headers': cells,
            'generation_seconds': round(seconds, 3),
            'xlsx_bytes': artifact.path.stat().st_size,
            'python_heap_peak_bytes_excluding_axes': peak,
        }
    finally:
        artifact.close()


if __name__ == '__main__':
    print(
        json.dumps(
            {
                'python': platform.python_version(),
                'platform': platform.platform(),
                'scope': 'export adapter only; not database, HTTP, Excel UI or concurrency',
                'measurements': [measure(10000, False), measure(1000, True)],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
