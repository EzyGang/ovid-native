import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.models import BaseModel
from ovid_core.services import (
    AgentServiceBinding,
    AgentServiceKey,
    AgentServiceMissingError,
    AgentServiceRef,
    AgentServices,
)
from ovid_core.testing import ScriptedModel
from ovid_core.tools.models import ToolResult
from pytest_mock import MockerFixture
from shell_support import build_shell_agent, get_tool_returns, run_in_workspace

from ovid_native.files.models import WorkspaceFileReadRequest
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.capability import WorkspaceCapability
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WORKSPACE_SERVICE_KEY, WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession
from ovid_native.workspace.toolsets import WorkspaceResultTool


class RootArgs(BaseModel):
    path: str


class RootContent(BaseModel):
    root: str
    first_line: str


class RootTool(WorkspaceResultTool[None, WorkspaceSession, RootArgs, ToolResult]):
    id = 'root_line'
    description = 'Report the workspace root and the first line of a file.'
    args_type = RootArgs
    result_type = ToolResult

    async def _build_content(self, arguments: RootArgs) -> BaseModel:
        read = await self._provider.files.read_file(WorkspaceFileReadRequest(path=arguments.path))
        return RootContent(root=str(self._provider.root), first_line=read.lines[0].text)


@dataclass(frozen=True, slots=True, kw_only=True)
class RootCapability(WorkspaceCapability[None]):
    id: str = field(default='root_reader', init=False)
    description: str = field(default='Root reader', init=False)

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset((WorkspaceOperation.FILES,))

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[None]:
        return CapabilityContributions(tools=(RootTool(provider=session),))


def test_public_capability_mounts_and_reads_root_and_files(tmp_path: Path) -> None:
    (tmp_path / 'a.txt').write_text('hello\n')
    model = ScriptedModel(('root_line', {'path': 'a.txt'}), 'done')

    async def scenario(workspace: NativeWorkspaceSession) -> str:
        assert workspace.root == tmp_path.resolve()
        agent = await build_shell_agent(model, workspace, capabilities=(RootCapability(),))
        return (await agent.run('Read the root.', deps=None)).output

    assert run_in_workspace(tmp_path, scenario) == 'done'
    assert model.visible_tools[0] == {'root_line'}
    [returned] = get_tool_returns(model.requests[-1])
    assert returned.content == {'root': str(tmp_path.resolve()), 'first_line': 'hello'}


def test_rootless_builder_session_has_no_root(mocker: MockerFixture) -> None:
    session = WorkspaceSessionBuilder().with_search_provider(mocker.Mock()).build()
    assert session.root is None
    asyncio.run(session.close())


def test_capability_rejects_binding_with_older_service_version(tmp_path: Path) -> None:
    workspace = NativeWorkspaceSession(root=tmp_path)
    assert WORKSPACE_SERVICE_KEY.api_version == 10
    old_binding = AgentServiceBinding[WorkspaceSession](
        ref=AgentServiceRef(key=AgentServiceKey(id=WORKSPACE_SERVICE_KEY.id, api_version=9)),
        value=workspace,
        provider='OldSession',
        features=workspace.features,
        identity=workspace.id.root,
    )
    with pytest.raises(AgentServiceMissingError, match='is not bound'):
        RootCapability().bind(AgentServices((old_binding,)))
    asyncio.run(workspace.close())
