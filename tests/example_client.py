import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import BinaryIO, cast

from ovid_core.config import ModelConfig, OvidConfig
from ovid_core.runtime import AgentEvent, ConversationId
from ovid_core.server import (
    AgentRunRequest,
    AgentRunResponse,
    ApplicationEvent,
    StdioCommandRequest,
    StdioCommandResultResponse,
    StdioEventResponse,
    StdioInitializedResponse,
    StdioInitializeRequest,
    StdioResponse,
    StdioRunRequest,
    StdioRunResultResponse,
)
from ovid_core.testing import ScriptedModel
from ovid_core.tools import DeferredToolAnswer
from pydantic import JsonValue, TypeAdapter
from pytest_mock import MockerFixture

from coding_agent.server import serve


EXAMPLES = Path(__file__).parents[1] / 'examples'
CONFIG = OvidConfig(models={'main': ModelConfig(provider='openai', model='scripted')})
_RESPONSE = TypeAdapter(StdioResponse)


class ExampleClient:
    """Speak the stdio protocol to one server and keep each event."""

    def __init__(self, requests: BinaryIO, responses: BinaryIO) -> None:
        self._requests = requests
        self._responses = responses
        self.events: list[AgentEvent | ApplicationEvent] = []

    async def run(
        self,
        prompt: str | None = None,
        *,
        answers: dict[str, DeferredToolAnswer] | None = None,
        conversation_id: ConversationId | None = None,
        continue_pending: bool = False,
    ) -> AgentRunResponse:
        request = AgentRunRequest(
            prompt=prompt, answers=answers, conversation_id=conversation_id, continue_pending=continue_pending
        )
        await self._send(StdioRunRequest(request_id='run', agent_id='coding', request=request))
        response = await self._read_result()
        assert isinstance(response, StdioRunResultResponse), response

        return response.result

    async def undo(self, conversation_id: ConversationId) -> JsonValue:
        arguments: JsonValue = {'conversation_id': str(conversation_id)}
        await self._send(StdioCommandRequest(request_id='undo', command_id='undo', arguments=arguments))
        response = await self._read_result()
        assert isinstance(response, StdioCommandResultResponse), response

        return response.result

    async def wait_for_event(self, name: str) -> None:
        while name not in {getattr(event, 'event', None) for event in self.events}:
            await self._read()

    async def initialize(self) -> StdioInitializedResponse:
        await self._send(StdioInitializeRequest(request_id='initialize'))
        response = await self._read_result()
        assert isinstance(response, StdioInitializedResponse), response

        return response

    async def _send(self, request: StdioInitializeRequest | StdioRunRequest | StdioCommandRequest) -> None:
        await asyncio.to_thread(self._requests.write, f'{request.model_dump_json()}\n'.encode())
        await asyncio.to_thread(self._requests.flush)

    async def _read_result(self) -> StdioResponse:
        while isinstance(response := await self._read(), StdioEventResponse):
            pass

        return response

    async def _read(self) -> StdioResponse:
        line = await asyncio.to_thread(self._responses.readline)
        assert line, 'The server ended without a response'
        response = _RESPONSE.validate_json(line)
        if isinstance(response, StdioEventResponse):
            self.events.append(response.event)

        return response


@asynccontextmanager
async def open_client(tmp_path: Path, mocker: MockerFixture, model: ScriptedModel) -> AsyncGenerator[ExampleClient]:
    """Serve the project `tmp_path/project` in this process, with pipes as its stdin and stdout."""
    stdin, requests = os.pipe()
    responses, stdout = os.pipe()

    with (
        open(stdin, encoding='utf-8') as server_input,
        open(responses, 'rb') as client_input,
        open(requests, 'wb') as client_output,
    ):
        server_output = open(stdout, 'w', encoding='utf-8')
        mocker.patch.object(sys, 'stdin', server_input)
        mocker.patch.object(sys, 'stdout', server_output)

        async def run_server() -> None:
            with server_output:
                await serve(tmp_path / 'project', state=tmp_path / 'state', config=CONFIG, model_factory=model)

        async with asyncio.timeout(60), asyncio.TaskGroup() as tasks:
            tasks.create_task(run_server())
            try:
                yield ExampleClient(client_output, client_input)
            finally:
                client_output.close()


@asynccontextmanager
async def open_process(*arguments: str | Path) -> AsyncGenerator[ExampleClient]:
    """Start a Python process that can import the example. It must end without an error after its input ends."""
    environment = {**os.environ, 'PYTHONPATH': str(EXAMPLES)}
    with subprocess.Popen(
        (sys.executable, *arguments), stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=environment
    ) as process:
        assert process.stdin is not None and process.stdout is not None
        async with asyncio.timeout(60):
            yield ExampleClient(cast(BinaryIO, process.stdin), cast(BinaryIO, process.stdout))
            process.stdin.close()
            assert await asyncio.to_thread(process.wait, 30) == 0
