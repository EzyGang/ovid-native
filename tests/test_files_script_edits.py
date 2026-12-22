import asyncio
from pathlib import Path
from typing import Any, cast

import pytest
from ovid_core.models import BaseModel
from ovid_core.read import ResourceLimits, ResourceRequest
from ovid_core.runtime import RunContext
from ovid_core.tools.base import BaseTool, ToolExecutionContext

from ovid_native.files import (
    ApplyPatchEditRequest,
    EditMode,
    EditModeToolset,
    EditPolicy,
    EditScriptFile,
    EditScriptResult,
    HashlineEditRequest,
    PatchEditEntry,
    PatchEditRequest,
    ReplaceEditRequest,
    WorkspaceFileReadRequest,
    WorkspaceFileSchemeHandler,
    WorkspaceUnseenLineError,
    WorkspaceWriteRequest,
    WriteTool,
)
from ovid_native.workspace.policy import WorkspacePolicy
from ovid_native.workspace.service import NativeWorkspaceSession


def create_script_context() -> ToolExecutionContext[None]:
    return ToolExecutionContext(run=cast('RunContext[None]', None), tool_call_id='call-1', script_call=True)


async def get_edit_tool(workspace: NativeWorkspaceSession) -> BaseTool[None, Any, Any]:
    toolset = EditModeToolset[None](
        provider=workspace.files,
        state=workspace.edit_mode,
        workspace=workspace,
        mode_providers=(),
        tool_text={mode: {} for mode in EditMode},
    )
    return (await toolset.get_tools(cast('RunContext[None]', None)))[0]


async def call_script(tool: BaseTool[None, Any, Any], arguments: BaseModel) -> tuple[EditScriptResult, list[str]]:
    result = await tool.execute(create_script_context(), arguments)
    assert tool.script_result_type is EditScriptResult
    return EditScriptResult.model_validate(result.content), result.metadata['changed_paths']


async def read_script_tag(workspace: NativeWorkspaceSession, path: str) -> str | None:
    handler = WorkspaceFileSchemeHandler(provider=workspace.files, state=workspace.edit_mode)
    return (await handler.resolve(path, ResourceRequest(), ResourceLimits(), create_script_context())).tag


@pytest.mark.parametrize(
    ('mode', 'request_model', 'expected'),
    (
        (
            EditMode.REPLACE,
            ReplaceEditRequest(path='source.txt', old_string='two', new_string='2'),
            [('update', 'source.txt', None)],
        ),
        (
            EditMode.PATCH,
            PatchEditRequest(
                path='source.txt',
                edits=(PatchEditEntry(operation='update', diff='@@\n-two\n+2', destination='moved.txt'),),
            ),
            [('move', 'source.txt', 'moved.txt')],
        ),
        (
            EditMode.APPLY_PATCH,
            ApplyPatchEditRequest(
                input='*** Begin Patch\n*** Add File: new.txt\n+new\n*** Update File: source.txt\n@@\n-two\n+2\n'
                '*** Delete File: old.txt\n*** End Patch'
            ),
            [('create', 'new.txt', None), ('update', 'source.txt', None), ('delete', 'old.txt', None)],
        ),
    ),
)
def test_script_edits_return_the_changed_files_with_their_new_tags(
    tmp_path: Path, mode: EditMode, request_model: BaseModel, expected: list[tuple[str, str, str | None]]
) -> None:
    async def run() -> None:
        (tmp_path / 'source.txt').write_text('one\ntwo\n')
        (tmp_path / 'old.txt').write_text('old\n')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=mode)
        for path in ('source.txt', 'old.txt'):
            await read_script_tag(workspace, path)

        edited, changed_paths = await call_script(await get_edit_tool(workspace), request_model)

        assert [(file.operation, file.path, file.destination) for file in edited.files] == expected
        assert changed_paths == [destination or path for _, path, destination in expected]
        assert (edited.commit_complete, edited.fuzzy_confidence) == (True, None)
        for file in edited.files:
            if file.operation == 'delete':
                assert (file.tag, file.lines) == (None, ())
                continue
            current = await workspace.files.read_file(WorkspaceFileReadRequest(path=file.destination or file.path))
            assert current.observation is not None
            assert file.tag == current.observation.tag
        await workspace.close()

    asyncio.run(run())


def test_script_tags_authorize_the_next_change_without_another_read(tmp_path: Path) -> None:
    async def run() -> None:
        source = tmp_path / 'source.txt'
        source.write_text('one\ntwo\nthree\n')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=EditMode.HASHLINE)
        edit = await get_edit_tool(workspace)
        write = WriteTool[None](provider=workspace.files, state=workspace.edit_mode)

        tag = await read_script_tag(workspace, 'source.txt')
        for statement in ('PUT 1:\n+first', 'PUT 3:\n+third'):
            patch = f'*** Begin Patch\n[source.txt#{tag}]\n{statement}\n*** End Patch\n'
            edited, changed_paths = await call_script(edit, HashlineEditRequest(input=patch))
            assert changed_paths == ['source.txt']
            tag = edited.files[0].tag
        assert source.read_text() == 'first\ntwo\nthird\n'

        source.write_text('external\n')
        tag = await read_script_tag(workspace, 'source.txt')
        for content in ('replaced\n', 'replaced again\n'):
            replaced, changed_paths = await call_script(
                write, WorkspaceWriteRequest(path='source.txt', content=content, operation='replace', tag=tag)
            )
            assert changed_paths == ['source.txt']
            tag = replaced.files[0].tag
        assert source.read_text() == 'replaced again\n'
        await workspace.close()

    asyncio.run(run())


def test_script_edit_returns_exactly_the_lines_that_the_next_edit_can_change(tmp_path: Path) -> None:
    async def edit_twice(root: Path, line: int) -> tuple[list[int], bool]:
        root.mkdir()
        source = root / 'source.txt'
        source.write_text(''.join(f'row {number:02}\n' for number in range(1, 11)))
        workspace = NativeWorkspaceSession(root=root, edit_mode=EditMode.REPLACE)
        await read_script_tag(workspace, 'source.txt:5-5')
        edit = await get_edit_tool(workspace)

        first, _ = await call_script(
            edit, ReplaceEditRequest(path='source.txt', old_string='row 05', new_string='new 05')
        )
        returned = first.files[0].lines
        current = source.read_text().splitlines()
        assert [row.text for row in returned] == [current[row.line_number - 1] for row in returned]

        try:
            await call_script(
                edit, ReplaceEditRequest(path='source.txt', old_string=current[line - 1], new_string='changed')
            )
            accepted = True
        except WorkspaceUnseenLineError:
            accepted = False
        await workspace.close()
        return [row.line_number for row in returned], accepted

    async def run() -> None:
        results = {line: await edit_twice(tmp_path / str(line), line) for line in range(1, 11)}

        accepted = [line for line, (_, is_accepted) in results.items() if is_accepted]
        assert 5 in accepted
        assert 10 not in accepted
        assert all(returned == accepted for returned, _ in results.values())

    asyncio.run(run())


def test_script_edit_reports_the_confidence_of_a_fuzzy_match(tmp_path: Path) -> None:
    async def run() -> None:
        (tmp_path / 'source.txt').write_text('load user record\n')
        workspace = NativeWorkspaceSession(
            root=tmp_path,
            edit_policy=EditPolicy(allow_fuzzy_replace=True, fuzzy_replace_threshold=0.8),
            edit_mode=EditMode.REPLACE,
        )
        await read_script_tag(workspace, 'source.txt')

        edited, _ = await call_script(
            await get_edit_tool(workspace),
            ReplaceEditRequest(path='source.txt', old_string='load usr record', new_string='load account record'),
        )
        await workspace.close()

        assert edited.fuzzy_confidence is not None
        assert 0.8 <= edited.fuzzy_confidence < 1

    asyncio.run(run())


def test_script_file_over_the_observation_limit_has_no_tag(tmp_path: Path) -> None:
    async def run() -> None:
        workspace = NativeWorkspaceSession(root=tmp_path, policy=WorkspacePolicy(max_observation_file_bytes=4))
        write = WriteTool[None](provider=workspace.files, state=workspace.edit_mode)

        created, changed_paths = await call_script(write, WorkspaceWriteRequest(path='large.txt', content='large\n'))
        read_tag = await read_script_tag(workspace, 'large.txt')
        await workspace.close()

        assert created.files == (
            EditScriptFile(operation='create', path='large.txt', destination=None, tag=None, lines=()),
        )
        assert changed_paths == ['large.txt']
        assert read_tag is None

    asyncio.run(run())
