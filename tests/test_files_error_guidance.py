import asyncio
from pathlib import Path

import pytest

from ovid_native.files.models import (
    HashlineEditRequest,
    WorkspaceCreateRequest,
    WorkspaceFileReadRequest,
    WorkspaceReplaceRequest,
)
from ovid_native.workspace.errors import WorkspaceHashlineRejectedError, WorkspaceWriteError
from ovid_native.workspace.service import NativeWorkspaceSession


def build_patch(tag: str, line: int, short_hash: str) -> str:
    return f'*** Begin Patch\n[source.txt#{tag}]\nPUT {line}:{short_hash}:\n+changed\n*** End Patch\n'


async def read_hashes(root: Path, path: str) -> dict[int, str]:
    other = NativeWorkspaceSession(root=root)
    observed = await other.files.read_file(WorkspaceFileReadRequest(path=path))
    await other.close()
    return {line.line_number: line.short_hash for line in observed.lines}


def test_unknown_tag_shows_current_rows_that_authorize_the_same_edit(tmp_path: Path) -> None:
    async def run() -> None:
        source = tmp_path / 'source.txt'
        source.write_text(''.join(f'line {number}\n' for number in range(1, 11)))
        hashes = await read_hashes(tmp_path, 'source.txt')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')

        with pytest.raises(WorkspaceHashlineRejectedError) as rejected:
            await workspace.files.apply_hashline(HashlineEditRequest(input=build_patch('F6F4', 5, hashes[5])))

        error = rejected.value
        assert str(error).splitlines()[0] == 'this session did not issue source.txt#F6F4'
        assert [(number, text) for number, _, text in error.rows] == [(line, f'line {line}') for line in range(3, 8)]
        await workspace.files.apply_hashline(HashlineEditRequest(input=build_patch(error.tag, 5, hashes[5])))
        assert source.read_text().splitlines()[3:6] == ['line 4', 'changed', 'line 6']
        await workspace.close()

    asyncio.run(run())


def test_tag_of_another_path_names_that_path_and_shows_target_rows(tmp_path: Path) -> None:
    async def run() -> None:
        (tmp_path / 'source.txt').write_text('line 1\nline 2\nline 3\n')
        (tmp_path / 'copy.txt').write_text('copy 1\ncopy 2\ncopy 3\n')
        hashes = await read_hashes(tmp_path, 'source.txt')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        copy = await workspace.files.read_file(WorkspaceFileReadRequest(path='copy.txt'))
        assert copy.observation is not None
        tag = copy.observation.tag

        with pytest.raises(WorkspaceHashlineRejectedError) as rejected:
            await workspace.files.apply_hashline(HashlineEditRequest(input=build_patch(tag, 2, hashes[2])))
        await workspace.close()

        error = rejected.value
        assert str(error).splitlines()[0] == f'source.txt#{tag} was issued for copy.txt, not for source.txt'
        assert error.path == 'source.txt'
        assert [text for _, _, text in error.rows] == ['line 1', 'line 2', 'line 3']

    asyncio.run(run())


def test_create_on_existing_file_names_the_replace_step(tmp_path: Path) -> None:
    async def run() -> None:
        notes = tmp_path / 'notes.txt'
        notes.write_text('one\n')
        workspace = NativeWorkspaceSession(root=tmp_path)
        create = WorkspaceCreateRequest(path='notes.txt', content='two\n')

        with pytest.raises(WorkspaceWriteError) as unread:
            await workspace.files.create_file(create)
        observed = await workspace.files.read_file(WorkspaceFileReadRequest(path='notes.txt'))
        assert observed.observation is not None
        tag = observed.observation.tag
        with pytest.raises(WorkspaceWriteError) as read:
            await workspace.files.create_file(create)
        await workspace.files.replace_file(
            WorkspaceReplaceRequest(path='notes.txt', content='two\n', expected_observation=tag)
        )
        await workspace.close()

        assert str(unread.value) == (
            'notes.txt already exists. To overwrite it, read notes.txt without a line range. Then send write with '
            'operation replace and the tag of its [notes.txt#TAG] header as expected_observation. To change part of '
            'it, use edit.'
        )
        assert str(read.value) == (
            f'notes.txt already exists. To overwrite it, send write with operation replace and expected_observation '
            f'{tag}. To change part of it, use edit.'
        )
        assert notes.read_text() == 'two\n'

    asyncio.run(run())
