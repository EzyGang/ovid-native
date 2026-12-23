import asyncio
from pathlib import Path
from typing import cast

import pytest
from ovid_core.runtime import RunContext
from ovid_core.tools.base import ToolExecutionContext
from read_support import create_core_read

from ovid_native.files import (
    EditMode,
    EditModeToolset,
    HashlineEditRequest,
    PatchEditEntry,
    PatchEditRequest,
    WorkspaceDeleteRequest,
    WorkspaceFileReadRequest,
    WorkspaceMoveRequest,
    WorkspaceWriteRequest,
    WriteTool,
)
from ovid_native.workspace.errors import WorkspaceHashlineRejectedError
from ovid_native.workspace.service import NativeWorkspaceSession


def create_tool_context() -> ToolExecutionContext[None]:
    return ToolExecutionContext(run=create_run_context(), tool_call_id='call-1')


def create_run_context() -> RunContext[None]:
    return cast('RunContext[None]', None)


def test_read_and_write_tools_return_their_results(tmp_path: Path) -> None:
    workspace = NativeWorkspaceSession(root=tmp_path)
    write_tool = WriteTool[None](provider=workspace.files, state=workspace.edit_mode)
    assert write_tool.args_type.model_json_schema()['properties'].keys() == {'path', 'content'}

    _, directory = asyncio.run(create_core_read(workspace)('.'))
    assert directory == {
        'status': 'ok',
        'kind': 'directory',
        'requested': '.',
        'path': '.',
        'scanned_entries': 0,
        'tree_lines': 0,
        'returned_lines': 0,
        'per_directory_child_limit': 12,
        'limited_directories': 0,
        'omitted_entries': 0,
        'scan_truncated': False,
        'truncated': False,
    }

    created = asyncio.run(
        write_tool.execute(
            create_tool_context(),
            WorkspaceWriteRequest(path='source.txt', content='one\n'),
        )
    )
    assert created.content == '[source.txt]\n1:one\n\nCreated source.txt.'
    observed = asyncio.run(workspace.files.read_file(WorkspaceFileReadRequest(path='source.txt')))
    assert observed.observation is not None
    assert observed.render().startswith('[source.txt#')
    replaced = asyncio.run(
        write_tool.execute(
            create_tool_context(),
            WorkspaceWriteRequest(path='source.txt', content='two\n'),
        )
    )
    assert replaced.metadata['mode'] == 'write'
    assert replaced.content == '[source.txt]\n1:two\n\nOverwrote the existing file source.txt.'
    workspace.policy.update(max_observation_file_bytes=2)
    unrendered = asyncio.run(
        write_tool.execute(
            create_tool_context(),
            WorkspaceWriteRequest(path='source.txt', content='two\n'),
        )
    )
    assert unrendered.content == 'Overwrote the existing file source.txt.'
    assert (tmp_path / 'source.txt').read_text() == 'two\n'
    asyncio.run(workspace.close())


def test_edit_mode_toolset_executes_patch_and_recaptures_each_step(tmp_path: Path) -> None:
    (tmp_path / 'source.txt').write_text('one\n')
    workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=EditMode.PATCH)
    asyncio.run(workspace.files.read_file(WorkspaceFileReadRequest(path='source.txt')))
    toolset = EditModeToolset[None](
        provider=workspace.files,
        state=workspace.edit_mode,
        workspace=workspace,
        mode_providers=(),
        tool_text={mode: {} for mode in EditMode},
    )
    tools = asyncio.run(toolset.get_tools(create_run_context()))
    assert [tool.id for tool in tools] == ['ovid_native.files.edit.patch']

    result = asyncio.run(
        tools[0].execute(
            create_tool_context(),
            PatchEditRequest(
                path='source.txt',
                edits=(PatchEditEntry(operation='delete'),),
            ),
        )
    )
    assert result.content == 'delete: source.txt'
    bound = asyncio.run(toolset.prepare_for_step(create_run_context()))
    workspace.edit_mode.set(EditMode.REPLACE)
    rebound = asyncio.run(bound.prepare_for_step(create_run_context()))
    assert [tool.id for tool in asyncio.run(rebound.get_tools(create_run_context()))] == [
        'ovid_native.files.edit.replace'
    ]
    asyncio.run(workspace.close())


def test_direct_delete_and_move_use_shared_file_engine(tmp_path: Path) -> None:
    workspace = NativeWorkspaceSession(root=tmp_path)
    created = asyncio.run(workspace.files.write_file(WorkspaceWriteRequest(path='./source.txt', content='one\n')))
    moved = asyncio.run(
        workspace.files.move_file(WorkspaceMoveRequest(path=r'.\source.txt', destination='./moved.txt'))
    )
    assert created.changes[0].path == 'source.txt'
    assert moved.changes[0].path == 'source.txt'
    assert moved.changes[0].destination == 'moved.txt'
    assert not (tmp_path / 'source.txt').exists()
    assert (tmp_path / 'moved.txt').read_text() == 'one\n'

    asyncio.run(workspace.files.read_file(WorkspaceFileReadRequest(path=r'.\moved.txt')))
    deleted = asyncio.run(workspace.files.delete_file(WorkspaceDeleteRequest(path='./moved.txt')))
    assert deleted.changes[0].path == 'moved.txt'
    assert deleted.post_edit_sources == ()
    assert not (tmp_path / 'moved.txt').exists()
    asyncio.run(workspace.close())


def test_read_and_hashline_tools_render_captured_source_modes(tmp_path: Path) -> None:
    async def run() -> None:
        source = tmp_path / 'source.txt'
        source.write_text('one\ntwo\nthree\n')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=EditMode.HASHLINE)
        read = create_core_read(workspace)
        observed, _ = await read('source.txt:1-2')
        header, first, _ = observed.splitlines()
        assert header.startswith('[source.txt#')

        toolset = EditModeToolset[None](
            provider=workspace.files,
            state=workspace.edit_mode,
            workspace=workspace,
            mode_providers=(),
            tool_text={mode: {} for mode in EditMode},
        )
        hashline = (await toolset.get_tools(create_run_context()))[0]
        locator = first.split('|', maxsplit=1)[0]
        patch = f'*** Begin Patch\n{header}\nPUT {locator}.={locator}:\n+changed\n*** End Patch\n'
        other = NativeWorkspaceSession(root=tmp_path)
        third = (await other.files.read_file(WorkspaceFileReadRequest(path='source.txt'))).lines[2].short_hash
        await other.close()
        unseen = patch.replace(f'PUT {locator}.={locator}', f'PUT 3:{third}.=3:{third}')
        with pytest.raises(WorkspaceHashlineRejectedError, match='source.txt:3'):
            await hashline.execute(create_tool_context(), HashlineEditRequest(input=unseen))
        edited = await hashline.execute(create_tool_context(), HashlineEditRequest(input=patch))
        assert cast(str, edited.content).startswith('[source.txt#')

        workspace.edit_mode.set(EditMode.APPLY_PATCH)
        partial, _ = await read('source.txt', offset=1, limit=1)
        assert partial.splitlines() == ['[source.txt]', '1:changed']
        await workspace.close()

    asyncio.run(run())
