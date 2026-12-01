import asyncio
import hashlib
import time
from pathlib import Path

import pytest
from documents_fixtures import documents_extension_of, documents_session, docx, paragraph, pdf, xlsx

from ovid_native.documents.errors import (
    DocumentsConfigurationError,
    DocumentsFormatError,
    DocumentsLimitError,
    DocumentsPathError,
)
from ovid_native.documents.models import (
    DocumentBytesRequest,
    DocumentDecodeRequest,
    DocumentEncoding,
    DocumentExtractRequest,
    DocumentInspectRequest,
    DocumentTableRequest,
    DocumentUnit,
)
from ovid_native.files.errors import WorkspaceBinaryFileError
from ovid_native.files.models import WorkspaceFileReadRequest
from ovid_native.workspace.errors import WorkspaceClosedError


def test_inspect_read_bytes_and_decode_text_report_file_facts(tmp_path: Path) -> None:
    (tmp_path / 'wide.txt').write_bytes('Grüße\n'.encode('utf-16')[:2] + 'Grüße\n'.encode('utf-16-le'))
    (tmp_path / 'data.bin').write_bytes(bytes(range(8)))
    session = documents_session(tmp_path)
    engine = documents_extension_of(session).engine

    async def run() -> None:
        inspection = await engine.inspect(DocumentInspectRequest(path='wide.txt', max_data_bytes=1024))
        window = await engine.read_bytes(DocumentBytesRequest(path='data.bin', offset=2, length=3))
        decoded = await engine.decode_text(DocumentDecodeRequest(path='wide.txt'))

        assert inspection.format == 'text'
        assert inspection.sha256 == hashlib.sha256((tmp_path / 'wide.txt').read_bytes()).hexdigest()
        assert inspection.encoding == DocumentEncoding(name='UTF-16LE', source='bom')
        assert inspection.data == (tmp_path / 'wide.txt').read_bytes()
        assert (window.offset, window.data, window.total_bytes) == (2, b'\x02\x03\x04', 8)
        assert (decoded.text, decoded.encoding) == ('Grüße\n', DocumentEncoding(name='UTF-16LE', source='bom'))
        assert not decoded.truncated and not decoded.malformed
        with pytest.raises(WorkspaceBinaryFileError):
            await session.files.read_file(WorkspaceFileReadRequest(path='wide.txt'))
        with pytest.raises(DocumentsConfigurationError, match='unknown encoding label: klingon'):
            await engine.decode_text(DocumentDecodeRequest(path='wide.txt', encoding='klingon'))
        await session.close()

    asyncio.run(run())


def test_extract_returns_pdf_pages_and_docx_sections_in_order(tmp_path: Path) -> None:
    (tmp_path / 'report.pdf').write_bytes(pdf(['Alpha page', 'Beta page', 'Gamma page']))
    body = paragraph('Overview', 'Heading1') + paragraph('Intro text') + paragraph('Details', 'Heading2')
    (tmp_path / 'guide.docx').write_bytes(docx(body))
    session = documents_session(tmp_path)
    engine = documents_extension_of(session).engine

    async def run() -> None:
        report = await engine.extract(DocumentExtractRequest(path='report.pdf'))
        guide = await engine.extract(DocumentExtractRequest(path='guide.docx', offset=1, max_data_bytes=10))

        assert (report.format, report.total_units, len(report.units)) == ('pdf', 3, 3)
        assert [unit.number for unit in report.units] == [1, 2, 3]
        assert all(text in unit.markdown for unit, text in zip(report.units, ('Alpha', 'Beta', 'Gamma'), strict=True))
        assert report.data is None
        assert (guide.format, guide.total_units, guide.offset, guide.data) == ('docx', 2, 1, None)
        assert guide.units == (DocumentUnit(number=2, title='Details', markdown='## Details'),)
        await session.close()

    asyncio.run(run())


def test_read_table_returns_header_rows_and_decodes_latin1_csv(tmp_path: Path) -> None:
    rows = [['name', 'qty'], ['apple', '3'], ['pear', '5'], ['fig', '7']]
    (tmp_path / 'stock.xlsx').write_bytes(xlsx('Stock', rows))
    (tmp_path / 'menu.csv').write_bytes('dish,price\ncafé crème,4\n'.encode('latin-1'))
    session = documents_session(tmp_path)
    engine = documents_extension_of(session).engine

    async def run() -> None:
        stock = await engine.read_table(DocumentTableRequest(path='stock.xlsx', limit=2))
        menu = await engine.read_table(DocumentTableRequest(path='menu.csv'))

        assert (stock.sheet, stock.sheets, stock.header) == ('Stock', ('Stock',), ('name', 'qty'))
        assert stock.rows == (('apple', '3'), ('pear', '5'))
        assert (stock.total_rows, stock.total_columns, stock.columns_truncated) == (3, 2, False)
        assert (menu.encoding, menu.rows) == ('windows-1252', (('café crème', '4'),))
        await session.close()

    asyncio.run(run())


def test_engine_maps_native_errors_to_typed_errors(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('notes')
    (tmp_path / 'bomb.docx').write_bytes(docx(paragraph(' ' * (65 * 1024 * 1024))))
    session = documents_session(tmp_path)
    engine = documents_extension_of(session).engine

    async def run() -> None:
        with pytest.raises(DocumentsPathError):
            await engine.inspect(DocumentInspectRequest(path='../outside.txt'))
        with pytest.raises(DocumentsFormatError, match='extract supports only PDF and DOCX'):
            await engine.extract(DocumentExtractRequest(path='notes.txt'))
        with pytest.raises(DocumentsLimitError, match='bomb.docx expands beyond the max_decompressed_bytes limit'):
            await engine.extract(DocumentExtractRequest(path='bomb.docx'))
        await session.close()
        with pytest.raises(WorkspaceClosedError):
            await engine.inspect(DocumentInspectRequest(path='notes.txt'))

    asyncio.run(run())


def test_cancelling_a_50_mib_decode_stops_within_100_ms(tmp_path: Path) -> None:
    (tmp_path / 'large.txt').write_bytes(b'caf\xe9 ' * (10 * 1024 * 1024))
    session = documents_session(tmp_path)
    engine = documents_extension_of(session).engine

    async def run() -> float:
        task = asyncio.create_task(engine.decode_text(DocumentDecodeRequest(path='large.txt')))
        await asyncio.sleep(0.05)
        assert not task.done()
        started = time.perf_counter()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        elapsed = time.perf_counter() - started
        await session.close()
        return elapsed

    assert asyncio.run(run()) < 0.1
