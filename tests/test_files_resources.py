import asyncio
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from ovid_core.errors import ToolExecutionError
from ovid_core.read import Resource, ResourceLimits, ResourceRequest, ResourceSource
from ovid_core.tools.base import ToolExecutionContext
from pytest_mock import MockerFixture
from read_support import create_core_read

from ovid_native.files import HashlineEditRequest, WorkspaceBytesReadRequest
from ovid_native.workspace.errors import WorkspaceHashlineRejectedError, WorkspaceLimitError, WorkspacePathError
from ovid_native.workspace.service import NativeWorkspaceSession


_PDF = b'%PDF-1.7 pages\n'


@dataclass(frozen=True, slots=True)
class FakePages:
    """Render the size of a source, and detect the PDF signature when `sniff_bytes` is not zero."""

    id: str = 'test.pages'
    media_types: tuple[str, ...] = ('application/pdf',)
    extensions: tuple[str, ...] = ('.pdf',)
    operations: tuple[str, ...] = ()
    sniff_bytes: int = 0
    names: list[str] = field(default_factory=list)

    def matches(self, head: bytes) -> bool:
        return head.startswith(b'%PDF')

    async def render(
        self,
        source: ResourceSource,
        request: ResourceRequest,
        limits: ResourceLimits,
        context: ToolExecutionContext[Any],
    ) -> Resource:
        del request, limits, context
        self.names.append(source.name)
        return Resource(text=f'{len(await source.read())} bytes of pages', offset=1, total=1)


def build_edit_without_receipt(path: str, content: bytes) -> HashlineEditRequest:
    tag = sha256(content).hexdigest()[:4].upper()
    return HashlineEditRequest(input=f'*** Begin Patch\n[{path}#{tag}]\nPUT 1:00.=1:00:\n+changed\n*** End Patch\n')


def test_read_bytes_stays_in_the_root_and_the_limit_and_records_no_observation(tmp_path: Path) -> None:
    async def run() -> None:
        (tmp_path / 'docs').mkdir()
        (tmp_path / 'docs' / 'a.pdf').write_bytes(_PDF)
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')

        complete = await workspace.files.read_bytes(WorkspaceBytesReadRequest(path='docs/a.pdf', max_bytes=64))
        head = await workspace.files.read_bytes(WorkspaceBytesReadRequest(path='docs/a.pdf', max_bytes=4, prefix=True))
        with pytest.raises(WorkspaceLimitError, match='over the read limit of 4 bytes'):
            await workspace.files.read_bytes(WorkspaceBytesReadRequest(path='docs/a.pdf', max_bytes=4))
        with pytest.raises(WorkspacePathError):
            await workspace.files.read_bytes(WorkspaceBytesReadRequest(path='../a.pdf', max_bytes=64))
        with pytest.raises(WorkspaceHashlineRejectedError, match='this session did not issue docs/a.pdf#'):
            await workspace.files.apply_hashline(build_edit_without_receipt('docs/a.pdf', _PDF))

        assert (complete.path, complete.data, complete.size) == ('docs/a.pdf', _PDF, len(_PDF))
        assert (head.data, head.size) == (b'%PDF', len(_PDF))
        await workspace.close()

    asyncio.run(run())


def test_format_reads_render_the_handler_output_and_never_authorize_edits(tmp_path: Path) -> None:
    async def run() -> None:
        (tmp_path / 'docs').mkdir()
        (tmp_path / 'docs' / 'a.pdf').write_bytes(_PDF)
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        pages = FakePages()
        read = create_core_read(workspace, formats=(pages,))

        result = await read.execute_read('docs/a.pdf')
        missing = await read.execute_read('missing.pdf')
        with pytest.raises(WorkspaceHashlineRejectedError, match='this session did not issue docs/a.pdf#'):
            await workspace.files.apply_hashline(build_edit_without_receipt('docs/a.pdf', _PDF))

        assert str(result.content).endswith(f'\n\n{len(_PDF)} bytes of pages')
        assert (result.metadata['immutable'], result.metadata['resource']) == (True, {})
        assert pages.names == ['docs/a.pdf', 'missing.pdf']
        assert str(missing.content).startswith('Cannot read `missing.pdf` (not_found): cannot inspect missing.pdf')
        await workspace.close()

    asyncio.run(run())


def test_detected_formats_take_binary_files_and_text_keeps_the_native_path(tmp_path: Path) -> None:
    async def run() -> None:
        (tmp_path / 'src').mkdir()
        (tmp_path / 'src' / 'app.py').write_text('value = 1\n')
        (tmp_path / 'scan.bin').write_bytes(b'%PDF\x00\xff')
        (tmp_path / 'notes.txt').write_text('one\ntwo\n')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        pages = FakePages(sniff_bytes=4)
        read = create_core_read(workspace, formats=(pages,))

        scan = await read.execute_read('scan.bin')
        notes, notes_metadata = await read('notes.txt')
        selected, _ = await read('notes.txt:2')
        directory, _ = await read('src')
        with pytest.raises(ToolExecutionError, match=r'^\[Could not read missing.txt: cannot inspect missing.txt'):
            await read('missing.txt')

        assert str(scan.content).endswith('6 bytes of pages')
        assert notes.splitlines()[0].startswith('[notes.txt#')
        assert len(notes_metadata['observations']) == 1
        assert selected.splitlines()[1].startswith('2:')
        assert directory.splitlines() == ['[src]', 'app.py']
        assert pages.names == ['scan.bin']
        await workspace.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    ('error', 'kind'),
    [(WorkspaceLimitError('grew over the limit'), 'too_large'), (WorkspacePathError('removed'), 'not_found')],
)
def test_format_reads_report_files_that_change_after_the_source_opens(
    tmp_path: Path, mocker: MockerFixture, error: Exception, kind: str
) -> None:
    (tmp_path / 'a.pdf').write_bytes(_PDF)
    workspace = NativeWorkspaceSession(root=tmp_path)
    read_bytes = workspace.files.read_bytes
    mocker.patch.object(
        workspace.files,
        'read_bytes',
        side_effect=[asyncio.run(read_bytes(WorkspaceBytesReadRequest(path='a.pdf', max_bytes=0, prefix=True))), error],
    )

    result = asyncio.run(create_core_read(workspace, formats=(FakePages(),)).execute_read('a.pdf'))

    assert result.content == f'Cannot read `a.pdf` ({kind}): {error}'
    asyncio.run(workspace.close())
