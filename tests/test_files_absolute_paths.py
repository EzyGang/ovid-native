import asyncio
from pathlib import Path

import pytest
from ovid_core.read import ResourceLimits
from pytest_mock import MockerFixture
from read_support import create_core_read

from ovid_native.files import (
    ApplyPatchEditRequest,
    HashlineEditRequest,
    ReplaceEditRequest,
    WorkspaceCreateRequest,
    WorkspaceDirectoryReadRequest,
    WorkspaceFileReadRequest,
    WorkspaceFileSchemeHandler,
    WorkspaceMoveRequest,
    WorkspaceReplaceRequest,
)
from ovid_native.search import GlobRequest
from ovid_native.workspace.errors import WorkspaceHashlineRejectedError, WorkspacePathError
from ovid_native.workspace.events import WorkspaceChangeEvent
from ovid_native.workspace.service import NativeWorkspaceSession


@pytest.mark.parametrize('form', ['configured', 'canonical'])
def test_file_tools_accept_absolute_paths_inside_either_root_form(tmp_path: Path, form: str) -> None:
    real = tmp_path / 'real'
    real.mkdir()
    link = tmp_path / 'link'
    link.symlink_to(real, target_is_directory=True)
    base = link if form == 'configured' else real.resolve()

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=link, edit_mode='hashline')
        created = await workspace.files.create_file(
            WorkspaceCreateRequest(path=f'{base}/new.txt', content='one\ntwo\n')
        )
        observed = await workspace.files.read_file(WorkspaceFileReadRequest(path=f'{base}/new.txt'))
        assert observed.observation is not None
        header = f'{base}/new.txt'.replace('\\', '\\\\').replace(']', '\\]')
        await workspace.files.apply_hashline(
            HashlineEditRequest(
                input=f'*** Begin Patch\n[{header}#{observed.observation.tag}]\n'
                f'PUT 2:{observed.lines[1].short_hash}:\n+TWO\n*** End Patch\n'
            )
        )
        found = await workspace.search.glob(GlobRequest(patterns=(f'{base}/*.txt',)))

        assert created.changes[0].path == observed.path == 'new.txt'
        assert (real / 'new.txt').read_text() == 'one\nTWO\n'
        assert [match.path for match in found.matches] == ['new.txt']
        await workspace.close()

    asyncio.run(run())


@pytest.mark.parametrize('form', ['direct', 'symlinked'])
def test_file_tools_edit_files_outside_the_root_only_after_a_read(tmp_path: Path, form: str) -> None:
    root, outside = _create_root_and_outside(tmp_path)
    base = outside
    if form == 'symlinked':
        base = tmp_path / 'link'
        base.symlink_to(outside, target_is_directory=True)
    notes = f'{base.as_posix()}/notes.txt'
    (outside / 'notes.txt').write_text('one\ntwo\n')

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=root, edit_mode='hashline')
        events: list[WorkspaceChangeEvent] = []
        workspace.change_events.subscribe(events.append)
        created = await workspace.files.create_file(
            WorkspaceCreateRequest(path=f'{base.as_posix()}/created.txt', content='new\n')
        )
        with pytest.raises(WorkspaceHashlineRejectedError, match='this session did not issue'):
            await workspace.files.apply_hashline(_build_hashline(notes, 'ABCD', '1:00', 'ONE'))
        observed = await workspace.files.read_file(WorkspaceFileReadRequest(path=notes))
        assert observed.observation is not None
        replaced = await workspace.files.replace_file(
            WorkspaceReplaceRequest(
                path=notes, content='one\ntwo\nthree\n', expected_observation=observed.observation.tag
            )
        )
        reread = await workspace.files.read_file(WorkspaceFileReadRequest(path=notes))
        assert reread.observation is not None
        await workspace.files.apply_hashline(
            _build_hashline(notes, reread.observation.tag, f'2:{reread.lines[1].short_hash}', 'TWO')
        )
        await workspace.files.read_file(WorkspaceFileReadRequest(path=notes))
        await workspace.files.replace(ReplaceEditRequest(path=notes, old_string='three', new_string='3'))
        await workspace.files.read_file(WorkspaceFileReadRequest(path=notes))
        await workspace.files.apply_patch(
            ApplyPatchEditRequest(input=f'*** Begin Patch\n*** Update File: {notes}\n@@\n-3\n+4\n*** End Patch')
        )

        assert created.changes[0].path == f'{base.as_posix()}/created.txt'
        assert observed.path == replaced.changes[0].path == notes
        assert (outside / 'created.txt').read_text() == 'new\n'
        assert (outside / 'notes.txt').read_text() == 'one\nTWO\n4\n'
        assert events == []
        await workspace.close()

    asyncio.run(run())


def test_reads_reach_text_bytes_and_directories_outside_the_root(tmp_path: Path, mocker: MockerFixture) -> None:
    root, outside = _create_root_and_outside(tmp_path)
    (outside / 'sub').mkdir()
    (outside / 'sub' / 'b.txt').write_text('b\n')
    (outside / 'guide.txt').write_text('alpha\n')
    (outside / 'a.pdf').write_bytes(b'%PDF-1.7\n')
    base = outside.as_posix()

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=root, edit_mode='hashline')
        read = create_core_read(workspace)
        handler = WorkspaceFileSchemeHandler(provider=workspace.files, state=workspace.edit_mode)
        text, _ = await read(f'{base}/guide.txt')
        directory, _ = await read(base)
        listing = await workspace.files.list_directory(WorkspaceDirectoryReadRequest(path=base, depth=2))
        source = await handler.open_source(f'{base}/a.pdf', ResourceLimits(), mocker.Mock())
        with pytest.raises(WorkspacePathError, match='remain relative'):
            await workspace.files.read_file(WorkspaceFileReadRequest(path='../outside/guide.txt'))

        assert text.splitlines()[0].startswith(f'[{base}/guide.txt#')
        assert directory.splitlines() == [f'[{base}]', 'a.pdf', 'guide.txt', 'sub/']
        assert [entry.path for entry in listing.entries] == [
            f'{base}/a.pdf',
            f'{base}/guide.txt',
            f'{base}/sub',
            f'{base}/sub/b.txt',
        ]
        assert (source.name, await source.read()) == (f'{base}/a.pdf', b'%PDF-1.7\n')
        await workspace.close()

    asyncio.run(run())


def test_moves_across_the_root_publish_only_the_workspace_side(tmp_path: Path) -> None:
    root, outside = _create_root_and_outside(tmp_path)
    (root / 'inside.txt').write_text('inside\n')
    moved = f'{outside.as_posix()}/moved.txt'

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=root, edit_mode='hashline')
        events: list[WorkspaceChangeEvent] = []
        workspace.change_events.subscribe(events.append)
        observed = await workspace.files.read_file(WorkspaceFileReadRequest(path='inside.txt'))
        assert observed.observation is not None
        await workspace.files.apply_hashline(
            HashlineEditRequest(
                input=f'*** Begin Patch\n[inside.txt#{observed.observation.tag}]\nMV {moved}\n*** End Patch\n'
            )
        )
        await workspace.files.read_file(WorkspaceFileReadRequest(path=moved))
        await workspace.files.move_file(WorkspaceMoveRequest(path=moved, destination='back.txt'))

        assert [(event.path, event.operation, event.destination) for event in events] == [
            ('inside.txt', 'delete', None),
            ('back.txt', 'create', None),
        ]
        assert (root / 'back.txt').read_text() == 'inside\n'
        await workspace.close()

    asyncio.run(run())


def _create_root_and_outside(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / 'root'
    outside = tmp_path / 'outside'
    root.mkdir()
    outside.mkdir()
    return root, outside


def test_create_with_parents_makes_nested_folders_outside_the_root(tmp_path: Path) -> None:
    root = tmp_path / 'root'
    root.mkdir()
    target = tmp_path / 'mock' / 'server' / 'server.mjs'

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=root)
        await workspace.files.create_file(
            WorkspaceCreateRequest(path=str(target), content='export {}\n', create_parents=True)
        )
        await workspace.close()

    asyncio.run(run())
    assert target.read_text() == 'export {}\n'


def _build_hashline(path: str, tag: str, anchor: str, text: str) -> HashlineEditRequest:
    return HashlineEditRequest(input=f'*** Begin Patch\n[{path}#{tag}]\nPUT {anchor}:\n+{text}\n*** End Patch\n')
