import asyncio
from pathlib import Path
from typing import Literal

import pytest
from ovid_core.capabilities import BaseCapability
from ovid_core.messages import AgentMessage
from ovid_core.permissions import PermissionPolicy, PermissionRequest
from ovid_core.read import ReadCapability
from ovid_core.testing import ScriptedModel
from ovid_core.testing.models import ToolCallStep
from ovid_core.tools.access import CallAccess, PathAccess
from pydantic import JsonValue
from pytest_mock import MockerFixture
from shell_support import build_shell_agent, get_tool_returns, run_in_workspace

from ovid_native.ast import AstCapability
from ovid_native.fff import FffCapability
from ovid_native.files import EditMode, WorkspaceFilesCapability
from ovid_native.images.capability import ViewImageCapability
from ovid_native.search import SearchCapability
from ovid_native.workspace.service import NativeWorkspaceSession


type Kind = Literal['read', 'write', 'search']

REWRITE = {
    'operations': [{'pattern': 'old', 'replacement': 'new'}],
    'language': 'python',
    'scan': {'paths': ['a.py']},
}


def build_access(kind: Kind, *paths: str) -> CallAccess:
    return CallAccess(complete=True, paths=tuple(PathAccess(path=path, kind=kind) for path in paths))


def record_accesses(
    folder: Path,
    mocker: MockerFixture,
    model: ScriptedModel,
    *capabilities: BaseCapability[None],
    edit_mode: str = 'hashline',
    refusal: str | None = 'Refused.',
) -> tuple[list[CallAccess], list[str]]:
    """Return the access and the outcome of each call. With a `refusal`, no call that names a path runs."""
    check = mocker.spy(PermissionPolicy, 'check')
    policy = PermissionPolicy(
        workspace=folder,
        mode='yolo',
        restricted_folders=() if refusal is None else (folder.anchor,),
        refusal=refusal,
    )

    async def run() -> list[str]:
        workspace = NativeWorkspaceSession(root=folder, edit_mode=edit_mode)
        agent = await build_shell_agent(model, workspace, capabilities=capabilities, permissions=policy)
        result = await agent.run('Go.', deps=None)
        await workspace.close()
        return [part.outcome for part in get_tool_returns(result.messages)]

    outcomes = asyncio.run(run())
    requests: list[PermissionRequest] = [call.args[1] for call in check.await_args_list]
    return [request.access for request in requests], outcomes


@pytest.mark.parametrize(
    ('path', 'opened'),
    (
        ('src/a.py', ('src/a.py',)),
        ('file://src/a.py', ('src/a.py',)),
        ('src/a.py:3-5', ('src/a.py:3-5', 'src/a.py')),
        ('a.py; dir\\b.py:7', ('a.py; dir/b.py:7', 'a.py', 'dir/b.py:7', 'a.py; dir/b.py', 'dir/b.py')),
        ('a.py;', ('a.py;',)),
        ('a.py;b.py:0', ('a.py;b.py:0', 'a.py', 'b.py:0')),
    ),
)
def test_a_read_names_each_path_that_it_can_open(
    tmp_path: Path, mocker: MockerFixture, path: str, opened: tuple[str, ...]
) -> None:
    model = ScriptedModel(('read', {'path': path}), 'Done.')

    accesses, outcomes = record_accesses(
        tmp_path, mocker, model, WorkspaceFilesCapability[None](), ReadCapability[None]()
    )

    assert accesses == [build_access('read', *opened)]
    assert outcomes == ['denied']


@pytest.mark.parametrize(
    ('mode', 'arguments', 'written'),
    (
        ('hashline', {'input': '*** Begin Patch\n[a.txt#1A2B]\nMV b.txt\n*** End Patch'}, ('a.txt', 'b.txt')),
        ('replace', {'path': 'dir\\a.txt', 'old_string': 'a', 'new_string': 'b'}, ('dir/a.txt',)),
        ('patch', {'path': 'a.txt', 'edits': [{'operation': 'delete'}]}, ('a.txt',)),
        ('apply_patch', {'input': '*** Begin Patch\n*** Delete File: a.txt\n*** End Patch'}, ('a.txt',)),
    ),
)
def test_a_change_names_each_path_that_it_writes(
    tmp_path: Path, mocker: MockerFixture, mode: EditMode, arguments: dict[str, JsonValue], written: tuple[str, ...]
) -> None:
    model = ScriptedModel([('edit', arguments), ('write', {'path': 'new.txt', 'content': 'x'})], 'Done.')

    accesses, outcomes = record_accesses(tmp_path, mocker, model, WorkspaceFilesCapability[None](), edit_mode=mode)

    assert accesses == [build_access('write', *written), build_access('write', 'new.txt')]
    assert outcomes == ['denied', 'denied']


def test_an_edit_that_shows_no_path_is_unknown(tmp_path: Path, mocker: MockerFixture) -> None:
    model = ScriptedModel(('edit', {'input': 'not a patch'}), 'Done.')

    accesses, _ = record_accesses(tmp_path, mocker, model, WorkspaceFilesCapability[None]())

    assert accesses == [CallAccess()]


def test_a_search_names_the_folder_before_its_first_wildcard(tmp_path: Path, mocker: MockerFixture) -> None:
    calls: list[tuple[ToolCallStep, tuple[str, ...]]] = [
        (('glob', {'patterns': ['src\\*.py', 'docs', '**/key.txt']}), ('src/', 'docs', '.')),
        (('glob', {}), ('.',)),
        (('find_files', {'query': 'key', 'constraints': {'include': ['../other/[ab].txt']}}), ('../other/',)),
        (('grep', {'query': 'key'}), ('.',)),
        (('multi_grep', {'patterns': ['key'], 'constraints': {'include': ['src']}}), ('src',)),
        (('ast_grep', {'pattern': 'f()', 'scan': {'paths': ['src/{a,b}.py']}}), ('src/',)),
        (('ast_edit_preview', {**REWRITE, 'scan': {'paths': ['src/a.py']}}), ('src/a.py',)),
    ]
    model = ScriptedModel([call for call, _ in calls], 'Done.')

    accesses, outcomes = record_accesses(
        tmp_path,
        mocker,
        model,
        FffCapability[None](include_glob=True, defer_loading=False),
        AstCapability[None](defer_loading=False),
    )

    assert accesses == [build_access('search', *roots) for _, roots in calls]
    assert outcomes == ['denied'] * len(calls)


def test_a_ripgrep_search_names_the_folders_of_its_scan(tmp_path: Path, mocker: MockerFixture) -> None:
    model = ScriptedModel(('grep', {'pattern': 'key', 'scan': {'paths': ['src', 'docs/*.md']}}), 'Done.')

    accesses, _ = record_accesses(tmp_path, mocker, model, SearchCapability[None]())

    assert accesses == [build_access('search', 'src', 'docs/')]


def test_a_rewrite_names_the_files_of_its_proposal(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / 'a.py').write_text('old\n')

    def apply_proposal(messages: tuple[AgentMessage, ...]) -> ToolCallStep:
        [preview] = [part.content for part in get_tool_returns(messages) if part.tool_name == 'ast_edit_preview']
        assert isinstance(preview, dict)
        return 'ast_edit_apply', {'proposal_id': preview['preview']['proposal_id']}

    model = ScriptedModel(
        ('ast_edit_preview', REWRITE), apply_proposal, ('ast_edit_apply', {'proposal_id': 'missing'}), 'Done.'
    )

    (_, applied, unknown), outcomes = record_accesses(
        tmp_path, mocker, model, AstCapability[None](defer_loading=False), refusal=None
    )

    assert applied == build_access('write', 'a.py')
    assert unknown == CallAccess()
    assert outcomes == ['success', 'success', 'failed']


def test_the_image_tool_names_its_image(tmp_path: Path, mocker: MockerFixture) -> None:
    model = ScriptedModel(('view_image', {'path': 'secret\\ui.png', 'question': 'What?'}), 'Done.')

    accesses, outcomes = record_accesses(
        tmp_path, mocker, model, ViewImageCapability[None](agent=mocker.Mock(), model='vision-model')
    )

    assert accesses == [build_access('read', 'secret/ui.png')]
    assert outcomes == ['denied']


def run_policy_scenario(folder: Path, model: ScriptedModel, policy: PermissionPolicy) -> list[tuple[str, JsonValue]]:
    async def scenario(workspace: NativeWorkspaceSession) -> list[tuple[str, JsonValue]]:
        capabilities = (WorkspaceFilesCapability[None](), ReadCapability[None]())
        agent = await build_shell_agent(model, workspace, capabilities=capabilities, permissions=policy)
        result = await agent.run('Go.', deps=None)
        return [(part.outcome, part.content) for part in get_tool_returns(result.messages)]

    return run_in_workspace(folder, scenario)


def test_a_restricted_folder_also_covers_a_symbolic_link_into_it(tmp_path: Path) -> None:
    (tmp_path / 'secret').mkdir()
    (tmp_path / 'secret/key.txt').write_text('token\n')
    (tmp_path / 'open').symlink_to(tmp_path / 'secret', target_is_directory=True)
    (tmp_path / 'a.txt').write_text('text\n')
    model = ScriptedModel([('read', {'path': 'open/key.txt'}), ('read', {'path': 'a.txt'})], 'Done.')
    policy = PermissionPolicy(workspace=tmp_path, restricted_folders=('secret',), refusal='No user.')

    denied, allowed = run_policy_scenario(tmp_path, model, policy)

    assert denied[0] == 'denied'
    assert str(denied[1]).startswith(f'Call denied: {(tmp_path / "secret").resolve()} is a restricted folder')
    assert allowed[0] == 'success'
