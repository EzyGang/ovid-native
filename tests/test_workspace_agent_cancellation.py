import asyncio
import socket
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from threading import Event

import pytest
from command_support import build_python_command
from ovid_core.capabilities.base import BaseCapability, CapabilityContributions
from ovid_core.hooks.base import BaseToolHook
from ovid_core.testing import ScriptedModel
from ovid_core.testing.models import ToolCallStep
from ovid_core.tools.base import BaseTool, ToolExecutionContext
from ovid_core.tools.models import ToolResult
from pytest_mock import MockerFixture
from shell_support import build_shell_agent

from ovid_native import _native
from ovid_native.command.models import WorkspaceCommandRequest
from ovid_native.search import SearchCapability
from ovid_native.workspace.models import WorkspaceCommandProvider
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession


class CommandTool(BaseTool[None, WorkspaceCommandRequest, ToolResult]):
    id = 'command'
    description = 'Run one workspace command.'
    args_type = WorkspaceCommandRequest
    result_type = ToolResult

    def __init__(self, *, provider: WorkspaceCommandProvider) -> None:
        self._provider = provider

    async def execute(
        self,
        context: ToolExecutionContext[None],
        arguments: WorkspaceCommandRequest,
    ) -> ToolResult:
        del context
        result = await self._provider.execute(arguments)
        return ToolResult(content=f'{result.head}{result.tail}')


async def cancel_run_during_tool(
    started: Callable[[], bool],
    *,
    call: ToolCallStep,
    capability: BaseCapability[None],
    workspace: NativeWorkspaceSession,
    mocker: MockerFixture,
) -> None:
    model = ScriptedModel(call, 'continued')
    hook = BaseToolHook[None]()
    tool_error = mocker.spy(hook, 'handle_tool_error')
    agent = await build_shell_agent(model, workspace, capabilities=(capability,), hooks=(hook,))

    task = asyncio.create_task(agent.run('Use the tool.', deps=None))
    async with asyncio.timeout(30):
        while not started():
            await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(model.requests) == 1
    tool_error.assert_not_called()


def test_cancelled_run_stops_native_command_without_tool_result(tmp_path: Path, mocker: MockerFixture) -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        workspace = NativeWorkspaceSession(root=tmp_path, enabled_operations=frozenset((WorkspaceOperation.COMMAND,)))
        with socket.create_server(('127.0.0.1', 0)) as listener:
            listener.setblocking(False)
            script = (
                'import socket, time; '
                f'peer = socket.create_connection(("127.0.0.1", {listener.getsockname()[1]})); '
                'time.sleep(30); peer.sendall(b"survived")'
            )
            process = asyncio.ensure_future(loop.sock_accept(listener))
            try:
                await cancel_run_during_tool(
                    process.done,
                    call=('command', {'command': build_python_command(script)}),
                    capability=BaseCapability[None](
                        id='command',
                        contributions=CapabilityContributions(tools=(CommandTool(provider=workspace.command),)),
                    ),
                    workspace=workspace,
                    mocker=mocker,
                )
                connection, _ = process.result()
                with connection, suppress(ConnectionResetError):
                    assert await loop.sock_recv(connection, 1) == b''
            finally:
                await workspace.close()

    asyncio.run(run())


def test_cancelled_run_cancels_native_grep_without_tool_result(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / 'source.txt').write_text('needle\n')
    started = Event()
    native_grep = mocker.spy(_native, 'search_grep')

    def grep_until_stopped(
        workspace: _native.NativeWorkspace,
        request: _native.NativeGrepRequest,
    ) -> _native.NativeGrepResult:
        started.set()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            native_grep(workspace, request)
        raise TimeoutError('native grep was not cancelled')

    mocker.patch('ovid_native.search.engine._native.search_grep', side_effect=grep_until_stopped)

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=tmp_path)
        try:
            await cancel_run_during_tool(
                started.is_set,
                call=('grep', {'pattern': 'needle'}),
                capability=SearchCapability[None](),
                workspace=workspace,
                mocker=mocker,
            )
        finally:
            await workspace.close()

    asyncio.run(run())
    assert isinstance(native_grep.spy_exception, _native.NativeSearchCancelledError)
