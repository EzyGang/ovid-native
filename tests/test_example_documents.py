import asyncio
import json
import os
import runpy
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase

import httpx2
from ovid_core.agents import AgentFactory
from ovid_core.config import ModelConfig, OvidConfig
from ovid_core.messages import AgentMessage, ToolReturnPart
from ovid_core.persistence import ConversationStore
from ovid_core.runtime import ConversationId
from ovid_core.server import AgentRunRequest, ASGIApplication
from ovid_core.testing import ConversationStoreSuite, ScriptedModel
from pydantic import JsonValue
from pytest_mock import MockerFixture

from document_assistant.assistant import build_app
from document_assistant.store import MessageStore
from ovid_native.workspace.service import NativeWorkspaceSession


CONVERSATION = ConversationId.new()


class TestMessageStore(ConversationStoreSuite, IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'messages.db'

    async def open_store(self) -> MessageStore:
        return MessageStore(self.path)

    async def crash_store(self, store: ConversationStore) -> None:
        """The store keeps no file open between two calls."""


async def ask(tmp_path: Path, model: ScriptedModel, prompt: str, *, token: str = 'alice-secret') -> list[JsonValue]:
    """Start a server on the documents, ask one question, and return the events of the answer."""
    config = OvidConfig(models={'main': ModelConfig(provider='test', model='scripted')})
    async with NativeWorkspaceSession(root=tmp_path / 'documents') as documents:
        app = await build_app(
            AgentFactory(config=config, model_factory=model),
            documents=documents,
            store=MessageStore(tmp_path / 'messages.db'),
            tokens={'alice': 'alice-secret', 'bob': 'bob-secret'},
        )
        return await request_answer(app, prompt, token=token)


async def request_answer(app: ASGIApplication, prompt: str, *, token: str) -> list[JsonValue]:
    body = AgentRunRequest(prompt=prompt, conversation_id=CONVERSATION).model_dump(mode='json')
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url='http://test') as client:
        headers = {'Authorization': f'Bearer {token}'}
        response = await client.post('/agents/documents/events', json=body, headers=headers)
    return [json.loads(line.removeprefix('data: ')) for line in response.text.splitlines() if line.startswith('data: ')]


def get_tool_results(messages: tuple[AgentMessage, ...]) -> list[tuple[str, str]]:
    parts = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
    return [(part.outcome, str(part.content)) for part in parts]


def test_assistant_answers_with_sources_and_a_new_server_continues_the_conversation(tmp_path: Path) -> None:
    documents = tmp_path / 'documents'
    documents.mkdir()
    (documents / 'travel.md').write_text('A trip needs the approval of a manager.\n')
    (tmp_path / 'salaries.md').write_text('Secret.\n')
    answer: dict[str, JsonValue] = {'text': 'A manager.', 'sources': ['travel.md']}
    first = ScriptedModel(
        ('grep', {'pattern': 'approval'}),
        [('read', {'path': 'travel.md'}), ('read', {'path': str(tmp_path / 'salaries.md')})],
        ('final_result', answer),
    )
    second = ScriptedModel(('final_result', {'text': 'I told you.', 'sources': []}))

    result = asyncio.run(ask(tmp_path, first, 'Who approves a trip?'))[-1]
    asyncio.run(ask(tmp_path, second, 'Who?'))

    assert isinstance(result, dict)
    assert (result['kind'], result['output']) == ('run_result', answer)
    searched, read, refused = get_tool_results(first.requests[-1])
    assert 'travel.md' in searched[1]
    assert (read[0], 'A trip needs' in read[1]) == ('success', True)
    assert (refused[0], 'Secret' in refused[1]) == ('failed', False)
    assert 'Who approves a trip?' in str(second.requests[0])


def test_assistant_refuses_a_client_without_the_token(tmp_path: Path) -> None:
    (tmp_path / 'documents').mkdir()
    model = ScriptedModel()

    [refused] = asyncio.run(ask(tmp_path, model, 'Who approves a trip?', token='wrong'))

    assert isinstance(refused, dict)
    assert (refused['code'], model.requests) == ('forbidden', [])


def test_assistant_refuses_the_conversation_of_another_user_and_one_without_an_owner(tmp_path: Path) -> None:
    (tmp_path / 'documents').mkdir()
    first = ScriptedModel(('final_result', {'text': 'A manager.', 'sources': []}))
    foreign = ScriptedModel()
    unowned = ConversationId.new()
    store = MessageStore(tmp_path / 'messages.db')

    asyncio.run(ask(tmp_path, first, 'Who approves a trip?'))
    [refused] = asyncio.run(ask(tmp_path, foreign, 'What did Alice ask?', token='bob-secret'))
    asyncio.run(store.append(unowned, asyncio.run(store.load(CONVERSATION))))

    assert isinstance(refused, dict)
    assert (refused['code'], foreign.requests) == ('forbidden', [])
    assert not asyncio.run(store.claim(unowned, 'bob'))


def test_command_line_serves_the_folder_and_checks_the_token(tmp_path: Path, mocker: MockerFixture) -> None:
    serve = mocker.patch('ovid_core.server.serve')
    mocker.patch.dict(os.environ, {'OPENAI_API_KEY': 'key', 'ASSISTANT_TOKENS': 'alice:alice-secret,bob:bob-secret'})
    mocker.patch.object(sys, 'argv', ['document_assistant', 'openai', 'gpt-6.1-sol', str(tmp_path)])

    runpy.run_module('document_assistant', run_name='__main__')

    [app] = serve.call_args.args
    [refused] = asyncio.run(request_answer(app, 'Who approves a trip?', token='wrong'))
    assert isinstance(refused, dict)
    assert refused['code'] == 'forbidden'
