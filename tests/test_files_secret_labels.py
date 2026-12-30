from pathlib import Path

import pytest
from ovid_core.capabilities.integrations import CodeModeCapabilityConfig, ProviderCapability
from ovid_core.models import BaseModel
from ovid_core.read import ReadCapability
from ovid_core.testing import ScriptedModel
from ovid_core.tools import ToolApproval
from shell_support import SECRET, build_context, build_shell_agent, get_tool_returns, run_in_workspace
from tool_support import create_edit_toolset

from ovid_native.ast import AstEditPreviewTool, AstRewriteOperation, AstRewritePreviewRequest, AstScanOptions
from ovid_native.files import (
    ApplyPatchEditRequest,
    EditMode,
    HashlineEditRequest,
    PatchEditEntry,
    PatchEditRequest,
    ReplaceEditRequest,
    WorkspaceDirectoryReadRequest,
    WorkspaceFileReadRequest,
    WorkspaceFilesCapability,
    WorkspaceWriteRequest,
    WriteTool,
)
from ovid_native.workspace.errors import WorkspaceWriteError
from ovid_native.workspace.service import NativeWorkspaceSession


LABEL = '[secret: key]'
SOURCE = f'key = {SECRET}\r\nport = 1\nend\r\n'.encode()


def build_edit(mode: EditMode, tag: str, old: int, text: str) -> BaseModel:
    """Build an edit that replaces the line `old` of `SOURCE` with `text`."""
    line = SOURCE.decode().splitlines()[old - 1]
    rows = f'@@\n-{line}\n+{text}'
    match mode:
        case EditMode.REPLACE:
            return ReplaceEditRequest(path='config.txt', old_string=line, new_string=text)
        case EditMode.PATCH:
            return PatchEditRequest(path='config.txt', edits=(PatchEditEntry(operation='update', diff=rows),))
        case EditMode.APPLY_PATCH:
            added = '*** Add File: new.txt\n+new'
            return ApplyPatchEditRequest(
                input=f'*** Begin Patch\n{added}\n*** Update File: config.txt\n{rows}\n*** End Patch'
            )
        case EditMode.HASHLINE:
            return HashlineEditRequest(
                input=f'*** Begin Patch\n[config.txt#{tag}]\nPUT {old}:\n+{text}\n*** End Patch\n'
            )


async def edit(workspace: NativeWorkspaceSession, mode: EditMode, old: int, text: str) -> None:
    read = await workspace.files.read_file(WorkspaceFileReadRequest(path='config.txt'))
    assert read.observation is not None
    [tool] = await create_edit_toolset(workspace).get_tools(build_context().run)
    await tool.execute(build_context(), build_edit(mode, read.observation.tag, old, text))


@pytest.mark.parametrize('mode', EditMode)
def test_an_edit_refuses_the_label_of_a_secret_and_an_edit_of_another_line_keeps_the_secret(
    tmp_path: Path, mode: EditMode
) -> None:
    config = tmp_path / 'config.txt'
    config.write_bytes(SOURCE)

    async def scenario(workspace: NativeWorkspaceSession) -> None:
        workspace.edit_mode.set(mode)
        with pytest.raises(WorkspaceWriteError, match=r'config.txt: the new text contains `\[secret: key\]`'):
            await edit(workspace, mode, 1, f'key = {LABEL} # new')
        assert config.read_bytes() == SOURCE
        assert not (tmp_path / 'new.txt').exists()

        await edit(workspace, mode, 2, 'port = 2 # [secret: other]')

    run_in_workspace(tmp_path, scenario)

    assert config.read_bytes() == SOURCE.replace(b'port = 1', b'port = 2 # [secret: other]')


@pytest.mark.parametrize('script_call', (False, True))
def test_a_write_refuses_a_new_label_and_accepts_a_label_that_the_file_contains(
    tmp_path: Path, script_call: bool
) -> None:
    config, notes = tmp_path / 'config.txt', tmp_path / 'notes.txt'
    config.write_bytes(SOURCE)
    notes.write_text(f'The label is {LABEL}.\n')

    async def scenario(workspace: NativeWorkspaceSession) -> None:
        write = WriteTool[None](provider=workspace.files, state=workspace.edit_mode)
        context = build_context(script_call=script_call)
        for path in ('config.txt', 'missing/new.txt'):
            with pytest.raises(WorkspaceWriteError, match='edit that changes only other lines'):
                await write.execute(context, WorkspaceWriteRequest(path=path, content=f'key = {LABEL}\n'))
        await write.execute(context, WorkspaceWriteRequest(path='notes.txt', content=f'{LABEL} is the label.\n'))
        listing = await workspace.files.list_directory(WorkspaceDirectoryReadRequest(path='.'))
        assert sorted(entry.path for entry in listing.entries) == ['config.txt', 'notes.txt']

    run_in_workspace(tmp_path, scenario)

    assert config.read_bytes() == SOURCE
    assert notes.read_text() == f'{LABEL} is the label.\n'


def test_a_script_that_writes_back_what_it_read_does_not_damage_the_file(tmp_path: Path) -> None:
    config = tmp_path / 'config.txt'
    config.write_bytes(SOURCE)
    script = (
        "text = str(await read(path='config.txt'))\n"
        "try:\n    write(path='config.txt', content=text)\n"
        'except Exception as error:\n    text = str(error)\ntext'
    )
    model = ScriptedModel(('run_code', {'code': script}), 'Done.')

    async def scenario(workspace: NativeWorkspaceSession) -> str:
        code_mode = ProviderCapability[None](
            id='code-mode', description='Scripts.', config=CodeModeCapabilityConfig(tools='no_approval')
        )
        agent = await build_shell_agent(
            model,
            workspace,
            capabilities=(ReadCapability[None](), WorkspaceFilesCapability[None](), code_mode),
            tool_approval=ToolApproval(required=False),
        )
        [returned] = get_tool_returns((await agent.run('Go.', deps=None)).messages)
        return str(returned.content)

    content = run_in_workspace(tmp_path, scenario)

    assert 'the new text contains `[secret: key]`' in content
    assert config.read_bytes() == SOURCE


def test_a_rewrite_refuses_a_label_that_its_pattern_does_not_have(tmp_path: Path) -> None:
    source = tmp_path / 'sample.py'
    source.write_text(f"connect('{SECRET}')\nprint('{LABEL}')\n")

    async def preview(workspace: NativeWorkspaceSession, pattern: str, replacement: str) -> str:
        tool = AstEditPreviewTool[None](provider=workspace.ast)
        request = AstRewritePreviewRequest(
            operations=(AstRewriteOperation(pattern=pattern, replacement=replacement),),
            scan=AstScanOptions(paths=('sample.py',)),
            language='python',
        )
        return str((await tool.execute(build_context(), request)).content)

    async def scenario(workspace: NativeWorkspaceSession) -> None:
        with pytest.raises(WorkspaceWriteError, match=r'contains `\[secret: key\]`'):
            await preview(workspace, 'connect($KEY)', f"open('{LABEL}')")
        assert f"open('{SECRET}')" in await preview(workspace, 'connect($KEY)', 'open($KEY)')
        assert f"log('{LABEL}')" in await preview(workspace, f"print('{LABEL}')", f"log('{LABEL}')")

    run_in_workspace(tmp_path, scenario)
