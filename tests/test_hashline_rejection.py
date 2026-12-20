import asyncio
from pathlib import Path

import pytest

from ovid_native.files.models import HashlineEditRequest, ReadLineRange, WorkspaceFileReadRequest
from ovid_native.workspace.errors import WorkspaceHashlineRejectedError
from ovid_native.workspace.service import NativeWorkspaceSession


def build_patch(tag: str, anchors: dict[int, str]) -> str:
    statements = ''.join(
        f'PUT {line}:{short_hash}.={line}:{short_hash}:\n+changed {line}\n' for line, short_hash in anchors.items()
    )
    return f'*** Begin Patch\n[source.txt#{tag}]\n{statements}*** End Patch\n'


def test_unseen_anchors_show_nearby_rows_and_accept_the_new_tag(tmp_path: Path) -> None:
    async def run() -> None:
        source = tmp_path / 'source.txt'
        source.write_text(''.join(f'line {number}\n' for number in range(1, 13)))
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        other = NativeWorkspaceSession(root=tmp_path)
        complete = await other.files.read_file(WorkspaceFileReadRequest(path='source.txt'))
        await other.close()
        hashes = {line.line_number: line.short_hash for line in complete.lines}
        partial = await workspace.files.read_file(
            WorkspaceFileReadRequest(path='source.txt', ranges=(ReadLineRange(start=1, end=1),))
        )
        assert partial.observation is not None

        with pytest.raises(WorkspaceHashlineRejectedError) as rejected:
            await workspace.files.apply_hashline(
                HashlineEditRequest(input=build_patch(partial.observation.tag, {4: hashes[4], 10: hashes[10]}))
            )

        error = rejected.value
        rows = [f'{number}:{hashes[number]}|line {number}' for number in (2, 3, 4, 5, 6)]
        rows += ['…', *(f'{number}:{hashes[number]}|line {number}' for number in (8, 9, 10, 11, 12))]
        assert str(error).splitlines() == [
            'workspace line was not observed: source.txt:4',
            f'Current rows of source.txt#{error.tag}:',
            *rows,
            'Send the edit again with this tag. Do not read the file again.',
        ]
        await workspace.files.apply_hashline(
            HashlineEditRequest(input=build_patch(error.tag, {4: hashes[4], 10: hashes[10]}))
        )
        assert source.read_text().splitlines()[3::6] == ['changed 4', 'changed 10']
        await workspace.close()

    asyncio.run(run())


def test_changed_anchor_shows_current_text_and_rejects_the_old_tag(tmp_path: Path) -> None:
    async def run() -> None:
        source = tmp_path / 'source.txt'
        source.write_text('one\ntwo\nthree\n')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        observed = await workspace.files.read_file(WorkspaceFileReadRequest(path='source.txt'))
        assert observed.observation is not None
        old_tag = observed.observation.tag
        source.write_text('one\nmodified\nthree\n')

        with pytest.raises(WorkspaceHashlineRejectedError) as rejected:
            await workspace.files.apply_hashline(
                HashlineEditRequest(input=build_patch(old_tag, {2: observed.lines[1].short_hash}))
            )

        error = rejected.value
        number, short_hash, text = error.rows[1]
        assert (number, text) == (2, 'modified')
        assert f'2:{short_hash}|modified' in str(error)
        with pytest.raises(WorkspaceHashlineRejectedError):
            await workspace.files.apply_hashline(HashlineEditRequest(input=build_patch(old_tag, {2: short_hash})))
        await workspace.files.apply_hashline(HashlineEditRequest(input=build_patch(error.tag, {2: short_hash})))
        assert source.read_text() == 'one\nchanged 2\nthree\n'
        await workspace.close()

    asyncio.run(run())


def test_same_tag_sections_of_one_file_apply_as_one_section(tmp_path: Path) -> None:
    path = 'python/sglang/srt/entrypoints/openai/serving_chat.py'
    source = tmp_path / path
    source.parent.mkdir(parents=True)
    source.write_text('import json\n\n\ndef serve():\n    value = 1\n    return value\n')

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        observed = await workspace.files.read_file(WorkspaceFileReadRequest(path=path))
        assert observed.observation is not None
        tag = observed.observation.tag
        hashes = [line.short_hash for line in observed.lines]
        await workspace.files.apply_hashline(
            HashlineEditRequest(
                input=f'*** Begin Patch\n[{path}#{tag}]\nPUT 5:{hashes[4]}.=6:{hashes[5]}:\n'
                '+    return time.time()\n'
                f'[{path}#{tag}]\nPUT >1:{hashes[0]}:\n+import time\n*** End Patch\n'
            )
        )
        await workspace.close()

    asyncio.run(run())
    assert source.read_text() == 'import json\nimport time\n\n\ndef serve():\n    return time.time()\n'


def test_section_without_statements_returns_the_current_tag(tmp_path: Path) -> None:
    async def run() -> None:
        source = tmp_path / 'source.txt'
        source.write_text('one\ntwo\nthree\nfour\n')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')

        with pytest.raises(WorkspaceHashlineRejectedError) as rejected:
            await workspace.files.apply_hashline(
                HashlineEditRequest(input='*** Begin Patch\n[source.txt#0000]\n*** End Patch\n')
            )

        error = rejected.value
        assert str(error).splitlines()[0] == (
            'Hashline section of source.txt has no statements. A section needs at least one statement.'
        )
        _, short_hash, _ = error.rows[0]
        await workspace.files.apply_hashline(HashlineEditRequest(input=build_patch(error.tag, {1: short_hash})))
        assert source.read_text() == 'changed 1\ntwo\nthree\nfour\n'
        await workspace.close()

    asyncio.run(run())
