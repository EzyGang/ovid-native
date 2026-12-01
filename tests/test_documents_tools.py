import asyncio
import base64
from pathlib import Path
from typing import cast

from documents_fixtures import PNG, documents_extension_of, documents_session, docx, paragraph, pdf, xlsx
from ovid_core.messages.content import BinaryContent
from ovid_core.tools.base import ToolExecutionContext
from ovid_core.tools.models import ToolResult

from ovid_native.documents.engine import DocumentsEngine
from ovid_native.documents.models import DocumentLimits, DocumentPathArgs, DocumentTableRequest, ExtractToolArgs
from ovid_native.documents.tools import ExtractTool, InspectTool, ReadTableTool
from ovid_native.workspace.service import NativeWorkspaceSession


def tool_context() -> ToolExecutionContext[None]:
    return cast('ToolExecutionContext[None]', None)


def limited_engine(session: NativeWorkspaceSession, limits: DocumentLimits) -> DocumentsEngine:
    return DocumentsEngine(session.extension_workspace_v1().workspace, limits=limits)


def test_inspect_tool_attaches_images_within_the_file_limit(tmp_path: Path) -> None:
    (tmp_path / 'pixel.png').write_bytes(PNG)
    (tmp_path / 'notes.txt').write_text('notes')
    session = documents_session(tmp_path)
    tool = InspectTool[None](engine=documents_extension_of(session).engine)
    small = InspectTool[None](engine=limited_engine(session, DocumentLimits(max_file_bytes=4)))

    async def run() -> tuple[ToolResult, ToolResult, ToolResult]:
        results = (
            await tool.execute(tool_context(), DocumentPathArgs(path='pixel.png')),
            await tool.execute(tool_context(), DocumentPathArgs(path='notes.txt')),
            await small.execute(tool_context(), DocumentPathArgs(path='pixel.png')),
        )
        await session.close()
        return results

    image, text, too_large = asyncio.run(run())

    assert image.files == (BinaryContent(data=base64.b64encode(PNG), media_type='image/png'),)
    assert 'type: image (image/png)' in str(image.content)
    assert str(image.content).endswith('[image attached]')
    assert 'encoding: UTF-8 (utf-8)' in str(text.content)
    assert text.files == ()
    assert text.metadata['format'] == 'text'
    assert too_large.files == ()
    assert str(too_large.content).endswith('[image not attached: it is larger than the max_file_bytes limit of 4]')


def test_extract_tool_returns_markdown_continuations_and_the_original(tmp_path: Path) -> None:
    (tmp_path / 'report.pdf').write_bytes(pdf(['Alpha page', 'Beta page', 'Gamma page']))
    (tmp_path / 'guide.docx').write_bytes(docx(paragraph('Overview', 'Heading1') + paragraph('Body')))
    session = documents_session(tmp_path)
    tool = ExtractTool[None](engine=documents_extension_of(session).engine)
    small = ExtractTool[None](engine=limited_engine(session, DocumentLimits(max_file_bytes=10, max_pages=2)))

    async def run() -> list[ToolResult]:
        results = [
            await tool.execute(tool_context(), ExtractToolArgs(path='report.pdf', include_original=True)),
            await small.execute(tool_context(), ExtractToolArgs(path='report.pdf', include_original=True)),
            await tool.execute(tool_context(), ExtractToolArgs(path='guide.docx', include_original=True)),
            await tool.execute(tool_context(), ExtractToolArgs(path='report.pdf', offset=9)),
        ]
        await session.close()
        return results

    full, windowed, guide, past = asyncio.run(run())

    assert full.files == (
        BinaryContent(data=base64.b64encode((tmp_path / 'report.pdf').read_bytes()), media_type='application/pdf'),
    )
    assert [f'## Page {number}' in str(full.content) for number in (1, 2, 3)] == [True, True, True]
    assert str(full.content).endswith('[original attached]')
    assert full.metadata == {
        'status': 'ok',
        'path': 'report.pdf',
        'format': 'pdf',
        'offset': 0,
        'returned_units': 3,
        'total_units': 3,
    }
    assert '[2 of 3 pages shown, max_pages limit 2; continue with offset=2]' in str(windowed.content)
    assert str(windowed.content).endswith('[original not attached: it is larger than the max_file_bytes limit of 10]')
    assert '## Section 1\n\n# Overview\n\nBody' in str(guide.content)
    assert [file.media_type for file in guide.files] == [
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    ]
    assert past.content == '[report.pdf has no pages or sections after offset=9]'


def test_read_table_tool_renders_rows_and_limits(tmp_path: Path) -> None:
    rows = [['name', 'qty', 'note'], ['ap|ple', '3', 'red'], ['pear', '5', 'green']]
    (tmp_path / 'stock.xlsx').write_bytes(xlsx('Stock', rows))
    (tmp_path / 'menu.csv').write_bytes('dish\ncafé\n'.encode('latin-1'))
    session = documents_session(tmp_path)
    tool = ReadTableTool[None](engine=limited_engine(session, DocumentLimits(max_rows=1, max_columns=2)))

    async def run() -> tuple[ToolResult, ToolResult]:
        results = (
            await tool.execute(tool_context(), DocumentTableRequest(path='stock.xlsx')),
            await tool.execute(tool_context(), DocumentTableRequest(path='menu.csv')),
        )
        await session.close()
        return results

    stock, menu = asyncio.run(run())

    assert stock.content == (
        'path: stock.xlsx (xlsx)\nsheet: Stock (sheets: Stock)\n\n| name | qty |\n| --- | --- |\n| ap\\|ple | 3 |\n'
        '[1 of 2 data rows shown, max_rows limit 1; continue with offset=1]\n'
        '[3 columns, only the first 2 shown (max_columns)]'
    )
    assert stock.metadata['total_rows'] == 2
    assert menu.content == 'path: menu.csv (csv)\nencoding: windows-1252\n\n| dish |\n| --- |\n| café |'


def test_expected_read_errors_are_diagnostic_text(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('notes')
    (tmp_path / 'large.pdf').write_bytes(pdf(['Large']))
    session = documents_session(tmp_path)
    tool = ExtractTool[None](engine=limited_engine(session, DocumentLimits(max_input_bytes=16)))

    async def run() -> tuple[ToolResult, ToolResult]:
        results = (
            await tool.execute(tool_context(), ExtractToolArgs(path='notes.txt')),
            await tool.execute(tool_context(), ExtractToolArgs(path='large.pdf')),
        )
        await session.close()
        return results

    unsupported, too_large = asyncio.run(run())

    assert unsupported.content == (
        'Document read failed: notes.txt is a text file, and extract supports only PDF and DOCX'
    )
    assert unsupported.metadata == {'status': 'error', 'path': 'notes.txt', 'error_type': 'DocumentsFormatError'}
    assert too_large.content == 'Document read failed: large.pdf is larger than the max_input_bytes limit of 16 bytes'
    assert too_large.metadata['error_type'] == 'DocumentsLimitError'
