import asyncio
import mimetypes
import threading
from pathlib import Path
from types import TracebackType
from typing import Self

import pytest
from documents_fakes import FakeReader, call, document_tools, reader_session
from pytest_mock import MockerFixture

from ovid_native.documents import DocumentLimits
from ovid_native.documents.policy import DocumentFile, DocumentPolicy
from ovid_native.documents.readers import DocumentReaders
from ovid_native.workspace.service import NativeWorkspaceSession


class BlockingStream:
    """A file stream whose first read blocks until the test releases it."""

    def __init__(self) -> None:
        self.reads = 0
        self.started = threading.Event()
        self.release = threading.Event()
        self.closed = threading.Event()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.closed.set()

    def read(self, size: int) -> bytes:
        self.reads += 1
        self.started.set()
        self.release.wait()
        return b'x' * size


def test_inspect_file_over_the_input_cap_skips_the_hash(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('0123456789')
    reader = FakeReader()
    session = reader_session(tmp_path, reader)
    tools = document_tools(session, limits=DocumentLimits(max_input_bytes=4))

    result = asyncio.run(call(tools, 'inspect_file', path='notes.txt'))

    assert result.content == '\n'.join(
        (
            'path: notes.txt',
            'size: 10 bytes',
            'sha256: not computed. The file is larger than max_input_bytes=4.',
            'mime_type: text/plain',
            'readers:',
            '- acme.reader: extract, table',
        )
    )
    assert result.metadata['status'] == 'ok'
    assert result.metadata['sha256'] is None
    assert reader.calls == []
    asyncio.run(session.close())


def test_cancelled_inspect_stops_hashing_at_the_next_chunk(tmp_path: Path, mocker: MockerFixture) -> None:
    stream = BlockingStream()
    mocker.patch.object(Path, 'open', return_value=stream)
    policy = DocumentPolicy(root=tmp_path, readers=DocumentReaders({}), limits=DocumentLimits())
    document = DocumentFile(path='large.bin', absolute=tmp_path / 'large.bin', size=10, mime_type=None)

    async def run() -> None:
        task = asyncio.create_task(policy.sha256(document))
        await asyncio.to_thread(stream.started.wait)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        stream.release.set()
        assert await asyncio.to_thread(stream.closed.wait, 10)

    asyncio.run(run())

    assert stream.reads == 1


def test_mime_guess_ignores_host_tables(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / 'scan.raw').write_bytes(b'\x00raw')
    (tmp_path / 'report.qqq').write_bytes(b'%PDF-1.7')
    session = NativeWorkspaceSession(root=tmp_path)
    tools = document_tools(session)
    mocker.patch.dict(mimetypes.types_map, {'.raw': 'image/RAW', '.qqq': 'application/x-host'})
    mocker.patch.object(mimetypes, 'guess_file_type', return_value=('image/RAW', None))

    scan = asyncio.run(call(tools, 'inspect_file', path='scan.raw'))
    report = asyncio.run(call(tools, 'inspect_file', path='report.qqq'))

    assert scan.metadata['mime_type'] is None
    assert report.metadata['mime_type'] == 'application/pdf'
    asyncio.run(session.close())
