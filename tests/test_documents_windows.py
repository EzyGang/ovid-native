import asyncio
from pathlib import Path

from documents_fakes import FakeReader, call, document_tools, reader_session
from pytest_mock import MockerFixture

from ovid_native.documents import DocumentLimits, DocumentSection, DocumentText, TableWindow


def test_page_cap_truncates_and_offset_continues(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('notes')
    reader = FakeReader(pages=5, greedy=True)
    session = reader_session(tmp_path, reader)
    tools = document_tools(session, limits=DocumentLimits(max_pages=2))

    async def run() -> None:
        first = await call(tools, 'extract_document', path='notes.txt', limit=10)
        last = await call(tools, 'extract_document', path='notes.txt', offset=first.metadata['next_offset'] or 0)
        beyond = await call(tools, 'extract_document', path='notes.txt', offset=9)

        assert (
            first.content
            == '## Page 1: Intro\n\npage 1\n\n## Page 2\n\npage 2\n\n[Pages 1-2 of 5. Continue with offset=2.]'
        )
        assert first.metadata['next_offset'] == 2
        assert first.metadata['returned'] == 2
        assert str(last.content).startswith('## Page 3\n\npage 3\n\n## Page 4\n\npage 4\n\n[Pages 3-4 of 5.')
        assert beyond.content == '[No page at offset=9. The document has 5 pages.]'
        assert beyond.metadata['next_offset'] is None
        assert [request.limit for _, request, _ in reader.calls] == [2, 2, 2]
        await session.close()

    asyncio.run(run())


def test_row_and_column_caps_truncate_and_offsets_continue(tmp_path: Path) -> None:
    (tmp_path / 'data.txt').write_text('data')
    reader = FakeReader(rows=5, columns=3, greedy=True)
    session = reader_session(tmp_path, reader)
    tools = document_tools(session, limits=DocumentLimits(max_rows=2, max_columns=2))

    async def run() -> None:
        first = await call(tools, 'read_table', path='data.txt', limit=50, column_limit=50)
        rest = await call(tools, 'read_table', path='data.txt', offset=4, column_offset=2)

        assert first.content == '\n'.join(
            (
                'path: data.txt',
                '',
                '| c0 | c1 |',
                '| --- | --- |',
                '| r0c0 | r0c1 |',
                '| r1c0 | r1c1 |',
                '[Rows 1-2 of 5. Continue with offset=2.]',
                '[Columns 1-2 of 3. Continue with column_offset=2.]',
            )
        )
        assert first.metadata['next_offset'] == 2
        assert first.metadata['next_column_offset'] == 2
        assert rest.content == 'path: data.txt\n\n| c2 |\n| --- |\n| r4c2 |'
        assert rest.metadata['next_offset'] is None
        assert rest.metadata['next_column_offset'] is None
        await session.close()

    asyncio.run(run())


def test_reader_truncation_and_sheet_names_are_shown(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / 'book.txt').write_text('book')
    reader = FakeReader(pages=1, rows=0, columns=0)
    session = reader_session(tmp_path, reader)
    tools = document_tools(session)
    mocker.patch.object(
        reader,
        'read_table',
        mocker.AsyncMock(
            return_value=TableWindow(
                sheets=('A', 'B'),
                sheet='B',
                header=(),
                rows=(('x|y\nz',),),
                offset=0,
                total_rows=1,
                total_columns=1,
                truncated=True,
            )
        ),
    )
    mocker.patch.object(
        reader,
        'extract',
        mocker.AsyncMock(
            return_value=DocumentText(
                unit='section', offset=0, total=1, sections=(DocumentSection(markdown=''),), truncated=True
            )
        ),
    )

    table = asyncio.run(call(tools, 'read_table', path='book.txt', sheet='B'))
    text = asyncio.run(call(tools, 'extract_document', path='book.txt'))

    assert table.content == '\n'.join(
        (
            'path: book.txt',
            'sheet: B (sheets: A, B)',
            '',
            '|  |',
            '| --- |',
            '| x\\|y z |',
            '[The reader shortened the text of one or more cells.]',
        )
    )
    assert text.content == '## Section 1\n\n[No text]\n\n[The reader shortened the text of one or more sections.]'
    asyncio.run(session.close())
