import asyncio
import base64
import hashlib
from pathlib import Path

import pytest
from documents_fakes import FakeReader, call, document_tools, reader_session
from ovid_core.messages.content import BinaryContent

from ovid_native.documents import DocumentLimits, DocumentReadError
from ovid_native.files import WorkspaceFileReadRequest
from ovid_native.workspace.errors import WorkspaceObservationNotFoundError, WorkspacePathError
from ovid_native.workspace.service import NativeWorkspaceSession


def test_inspect_file_works_without_readers(tmp_path: Path) -> None:
    (tmp_path / 'report.pdf').write_bytes(b'%PDF-1.7 body')
    (tmp_path / 'scan').write_bytes(b'\x89PNG\r\n\x1a\nrest')
    (tmp_path / 'blob').write_bytes(b'\x00\x01')
    session = NativeWorkspaceSession(root=tmp_path)
    tools = document_tools(session)

    report = asyncio.run(call(tools, 'inspect_file', path='report.pdf'))
    scan = asyncio.run(call(tools, 'inspect_file', path='scan'))
    blob = asyncio.run(call(tools, 'inspect_file', path='blob'))

    assert report.content == '\n'.join(
        (
            'path: report.pdf',
            'size: 13 bytes',
            f'sha256: {hashlib.sha256(b"%PDF-1.7 body").hexdigest()}',
            'mime_type: application/pdf',
            'readers: none',
        )
    )
    assert report.metadata == {
        'status': 'ok',
        'path': 'report.pdf',
        'size': 13,
        'sha256': hashlib.sha256(b'%PDF-1.7 body').hexdigest(),
        'mime_type': 'application/pdf',
        'readers': [],
    }
    assert scan.metadata['mime_type'] == 'image/png'
    assert blob.metadata['mime_type'] is None
    assert 'mime_type: unknown' in str(blob.content)
    asyncio.run(session.close())


def test_paths_must_stay_inside_the_root_and_identify_a_file(tmp_path: Path) -> None:
    root = tmp_path / 'root'
    (root / 'folder').mkdir(parents=True)
    (tmp_path / 'secret.txt').write_text('secret')
    (root / 'link.txt').symlink_to(tmp_path / 'secret.txt')
    reader = FakeReader()
    session = reader_session(root, reader)
    tools = document_tools(session)

    for path in ('../secret.txt', 'link.txt', str(tmp_path / 'secret.txt')):
        with pytest.raises(WorkspacePathError, match='outside the workspace'):
            asyncio.run(call(tools, 'extract_document', path=path))
    for path in ('folder', 'missing.txt'):
        with pytest.raises(WorkspacePathError, match='does not identify a file'):
            asyncio.run(call(tools, 'inspect_file', path=path))
    assert reader.calls == []
    asyncio.run(session.close())


def test_input_cap_gives_diagnostic_text_without_calling_the_reader(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('0123456789')
    reader = FakeReader()
    session = reader_session(tmp_path, reader)
    tools = document_tools(session, limits=DocumentLimits(max_input_bytes=4))

    for name in ('extract_document', 'read_table'):
        result = asyncio.run(call(tools, name, path='notes.txt'))
        assert (
            result.content == 'Cannot read notes.txt (too_large): the file has 10 bytes, more than max_input_bytes=4.'
        )
        assert result.metadata == {'status': 'error', 'path': 'notes.txt', 'kind': 'too_large'}
    assert reader.calls == []
    asyncio.run(session.close())


def test_reader_errors_and_missing_readers(tmp_path: Path) -> None:
    (tmp_path / 'locked.txt').write_text('locked')
    (tmp_path / 'other.qqq').write_bytes(b'PK\x03\x04')
    encrypted = reader_session(tmp_path, FakeReader(error=DocumentReadError('encrypted')))
    broken = reader_session(tmp_path, FakeReader(error=RuntimeError('reader bug')))
    extract_only = reader_session(tmp_path, FakeReader(operations=frozenset({'extract'})))

    locked = asyncio.run(call(document_tools(encrypted), 'extract_document', path='locked.txt'))
    unknown = asyncio.run(call(document_tools(encrypted), 'read_table', path='other.qqq'))
    no_table = asyncio.run(call(document_tools(extract_only), 'read_table', path='locked.txt'))

    assert locked.content == 'Cannot read locked.txt (encrypted): the document is encrypted.'
    assert locked.metadata['kind'] == 'encrypted'
    assert unknown.content == (
        'Cannot read other.qqq (unsupported): no document reader can table this format (application/zip).'
    )
    assert no_table.metadata['kind'] == 'unsupported'
    with pytest.raises(RuntimeError, match='reader bug'):
        asyncio.run(call(document_tools(broken), 'read_table', path='locked.txt'))
    for session in (encrypted, broken, extract_only):
        asyncio.run(session.close())


def test_include_original_respects_the_file_cap(tmp_path: Path) -> None:
    (tmp_path / 'small.raw').write_bytes(b'\x00raw')
    (tmp_path / 'notes.txt').write_text('notes')
    reader = FakeReader(formats=frozenset({'.raw', 'text/plain'}))
    session = reader_session(tmp_path, reader)
    tools = document_tools(session)
    capped = document_tools(session, limits=DocumentLimits(max_file_bytes=2))

    small = asyncio.run(call(tools, 'extract_document', path='small.raw', limit=1, include_original=True))
    text = asyncio.run(call(tools, 'extract_document', path='notes.txt', limit=1, include_original=True))
    large = asyncio.run(call(capped, 'extract_document', path='small.raw', limit=1, include_original=True))
    plain = asyncio.run(call(tools, 'extract_document', path='small.raw', limit=1))

    assert small.files == (BinaryContent(data=base64.b64encode(b'\x00raw'), media_type='application/octet-stream'),)
    assert str(small.content).endswith('[The original file is returned.]')
    assert text.files == (BinaryContent(data=base64.b64encode(b'notes'), media_type='text/plain'),)
    assert large.files == ()
    assert str(large.content).endswith(
        '[The original file is not returned. It has 4 bytes, more than max_file_bytes=2.]'
    )
    assert plain.files == ()
    asyncio.run(session.close())


def test_document_results_never_authorize_edits(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('notes\n')
    session = reader_session(tmp_path, FakeReader())
    reading = NativeWorkspaceSession(root=tmp_path)
    tools = document_tools(session)

    async def run() -> None:
        results = [
            await call(tools, name, path='notes.txt') for name in ('inspect_file', 'extract_document', 'read_table')
        ]
        observation = (await reading.files.read_file(WorkspaceFileReadRequest(path='notes.txt'))).observation
        assert observation is not None

        assert all('observations' not in result.metadata for result in results)
        assert (await reading.observations.resolve_observation('notes.txt', observation.tag)).path == 'notes.txt'
        with pytest.raises(WorkspaceObservationNotFoundError):
            await session.observations.resolve_observation('notes.txt', observation.tag)
        await session.close()
        await reading.close()

    asyncio.run(run())
