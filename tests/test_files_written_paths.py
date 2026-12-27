import asyncio
from pathlib import Path
from typing import cast

import pytest
from ovid_core.runtime.context import RunContext
from ovid_core.tools.base import ToolExecutionContext
from pydantic import JsonValue

from ovid_native.files.edit_modes import EditMode
from ovid_native.files.edit_tools import EDIT_MODE_TOOLS
from ovid_native.files.models import WorkspaceFileReadRequest
from ovid_native.files.tools import WriteTool
from ovid_native.files.written_paths import list_written_paths
from ovid_native.workspace.evidence import capture_source_presentation
from ovid_native.workspace.service import NativeWorkspaceSession


_SOURCES = ('a.txt', 'b[1].txt', 'c d.txt', 'dir/e.txt')


@pytest.mark.parametrize('tool', ['write', *EditMode])
def test_written_paths_are_the_paths_that_a_call_changes_on_the_disk(tmp_path: Path, tool: str) -> None:
    root, outside = tmp_path / 'root', tmp_path / 'outside'
    (root / 'dir').mkdir(parents=True)
    outside.mkdir()
    (tmp_path / 'link').symlink_to(outside, target_is_directory=True)
    for path in _SOURCES:
        (root / path).write_text(f'{path}\n')

    async def run() -> list[tuple[set[Path], set[Path]]]:
        workspace = NativeWorkspaceSession(root=root, edit_mode='hashline' if tool == 'write' else tool)
        tags: dict[str, str] = {}
        for path in _SOURCES:
            read = await workspace.files.read_file(WorkspaceFileReadRequest(path=path))
            assert read.observation is not None
            tags[path] = read.observation.tag
        results = []
        for arguments in _build_calls(tags, tmp_path.as_posix())[tool]:
            before = _read_files(tmp_path)
            await _run_call(workspace, tool, arguments)
            after = _read_files(tmp_path)
            paths = list_written_paths(arguments) or ()
            listed = {(root / path.replace('\\', '/')).resolve() for path in paths}
            results.append((listed, {path for path, _ in before ^ after}))
        await workspace.close()
        return results

    for listed, changed in asyncio.run(run()):
        assert changed
        assert listed == changed


@pytest.mark.parametrize(
    ('arguments', 'paths'),
    (
        ({'path': 'a.txt', 'edits': [{'destination': 'b.txt'}, {'destination': 1}, 'bad']}, ('a.txt', 'b.txt')),
        ({'input': '*** Begin Patch\n*** Add File: a.txt\nbad\n*** Move to: b.txt\n*** End Patch'}, ('a.txt', 'b.txt')),
        ({'input': '*** Begin Patch\n*** Add File: a.txt\n*** Copy File: b.txt\n*** End Patch'}, None),
        ({'input': '*** Begin Patch\n[a.txt#1A2B]\nREM\n'}, None),
        ({'input': '*** Begin Patch\n*** End Patch'}, None),
        ({'content': 'a'}, None),
    ),
)
def test_written_paths_of_a_rejected_call_are_complete_or_unknown(
    arguments: dict[str, JsonValue], paths: tuple[str, ...] | None
) -> None:
    assert list_written_paths(arguments) == paths


def _build_calls(tags: dict[str, str], base: str) -> dict[str, tuple[dict[str, JsonValue], ...]]:
    return {
        'write': (
            {'path': 'new/deep.txt', 'content': 'new\n'},
            {'path': './a.txt', 'content': 'changed\n'},
            {'path': f'{base}/link/new.txt', 'content': 'new\n'},
        ),
        EditMode.REPLACE: ({'path': 'dir\\e.txt', 'old_string': 'e.txt', 'new_string': 'changed'},),
        EditMode.PATCH: (
            {'path': 'new.txt', 'edits': [{'operation': 'create', 'diff': '+new'}]},
            {'path': 'b[1].txt', 'edits': [{'operation': 'delete'}]},
            {
                'path': 'a.txt',
                'edits': [
                    {'operation': 'update', 'diff': '@@\n-a.txt\n+b', 'destination': f'{base}/link/../moved.txt'}
                ],
            },
        ),
        EditMode.APPLY_PATCH: (
            {
                'input': '*** Begin Patch\n*** Update File: a.txt\n@@\n-a.txt\n+*** Delete File: dir/e.txt\n'
                f'*** Update File: c d.txt\n*** Move to: {base}/link/moved file.txt\n@@\n-c d.txt\n+moved\n'
                '*** Add File: new file.txt\n+new\n*** Delete File: b[1].txt\n*** End Patch'
            },
        ),
        EditMode.HASHLINE: (
            {
                'input': f'*** Begin Patch\n[a.txt#{tags["a.txt"]}]\nPUT >$:\n+[dir/e.txt#{tags["dir/e.txt"]}]\n+REM\n'
                f'[b\\[1\\].txt#{tags["b[1].txt"]}]\nMV moved\\].txt\n'
                f'[c d.txt#{tags["c d.txt"]}]\nMV "{base}/link/moved file.txt"\n*** End Patch\n'
            },
            {'input': f'[./dir/e.txt#{tags["dir/e.txt"]}]\nREM\n'},
        ),
    }


async def _run_call(workspace: NativeWorkspaceSession, name: str, arguments: dict[str, JsonValue]) -> None:
    context = ToolExecutionContext(run=cast('RunContext[None]', None), tool_call_id='call-1')
    if name == 'write':
        write = WriteTool[None](provider=workspace.files, state=workspace.edit_mode)
        await write.execute(context, write.args_type.model_validate(arguments))
        return
    edit = EDIT_MODE_TOOLS[EditMode(name)](
        provider=workspace.files,
        mutation=workspace.edit_mode.capture(),
        presentation=capture_source_presentation(name, 1),
    )
    await edit.execute(context, edit.args_type.model_validate(arguments))


def _read_files(folder: Path) -> set[tuple[Path, str]]:
    return {(path.resolve(), path.read_text()) for path in folder.rglob('*') if path.is_file()}
