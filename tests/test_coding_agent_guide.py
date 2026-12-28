import asyncio
import importlib
import json
import os
import sys
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, chdir
from functools import partial
from pathlib import Path
from types import ModuleType

import pytest
from example_client import CONFIG, EXAMPLES
from guide_steps import write_step
from ovid_core.agents import AgentFactory
from ovid_core.messages import ToolReturnPart
from ovid_core.testing import ScriptedModel, StdioClient, open_stdio_client, open_stdio_process
from ovid_core.tools import ToolCallApproved
from pydantic import JsonValue
from pytest_mock import MockerFixture


type Steps = list[JsonValue]
type OpenStep = Callable[[int], Path]

EDIT = '*** Begin Patch\n*** Update File: app.py\n@@\n-limit = 1\n+limit = 2\n*** End Patch'


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / 'project'
    folder.mkdir()
    (folder / 'app.py').write_text('limit = 1\n')
    return folder


@pytest.fixture
def open_step(tmp_path: Path, mocker: MockerFixture) -> OpenStep:
    """Return a function that writes the files after a step, and lets this test import them."""

    def write_files(number: int) -> Path:
        folder = tmp_path / 'my-agent'
        write_step(number, folder)
        mocker.patch.object(sys, 'path', [str(folder), *sys.path])
        mocker.patch.dict(os.environ, {'PYTHONPATH': str(folder), 'OPENAI_API_KEY': 'my-secret-key'})
        others = {name: module for name, module in sys.modules.items() if name.partition('.')[0] != 'coding_agent'}
        mocker.patch.dict(sys.modules, others, clear=True)
        # The example has the same package name, and a test of the example would prove nothing about the guide.
        assert importlib.import_module('coding_agent').__file__ == str(folder / 'coding_agent/__init__.py')
        return folder

    return write_files


def open_server(project: Path, model: ScriptedModel) -> AbstractAsyncContextManager[StdioClient]:
    serve = importlib.import_module('coding_agent.server').serve
    return open_stdio_client(
        partial(serve, project, state=project.parent / 'state', config=CONFIG, model_factory=model)
    )


def get_results(model: ScriptedModel) -> list[tuple[str, str, str]]:
    return [
        (part.tool_name, part.outcome, str(part.content))
        for message in model.requests[-1]
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


def ask(model: ScriptedModel, prompt: str, mocker: MockerFixture) -> None:
    program: ModuleType = importlib.import_module('ask')
    mocker.patch.object(program, 'AgentFactory', partial(AgentFactory, model_factory=model))
    asyncio.run(program.ask(prompt))


def chat(mocker: MockerFixture, steps: Steps, lines: list[str], *arguments: Path) -> None:
    """Type `lines` into the client of the guide. Its server has a scripted model in place of a provider."""
    client: ModuleType = importlib.import_module('client')
    start = asyncio.create_subprocess_exec
    script = Path(__file__).with_name('guide_process.py')

    def start_scripted(*_: str, **options: int) -> object:
        return start(sys.executable, script, json.dumps(steps), *arguments, **options)

    mocker.patch.object(client.asyncio, 'create_subprocess_exec', start_scripted)
    mocker.patch('builtins.input', side_effect=[*lines, ''])
    asyncio.run(client.main())


def test_step_1_asks_a_model(open_step: OpenStep, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]) -> None:
    open_step(1)

    ask(ScriptedModel('I can read code.'), 'What can you do?', mocker)

    assert capsys.readouterr().out == 'I can read code.\n'


def test_step_2_reads_and_searches_without_a_secret(open_step: OpenStep, project: Path, mocker: MockerFixture) -> None:
    open_step(2)
    (project / '.env').write_text('KEY=my-secret-key\n')
    model = ScriptedModel([('grep', {'pattern': 'limit'}), ('read', {'path': '.env'})], 'Done.')

    with chdir(project):
        ask(model, 'What is the limit?', mocker)

    searched, read = get_results(model)
    assert (searched[:2], 'app.py' in searched[2]) == (('grep', 'success'), True)
    assert (read[:2], 'KEY=[secret: OPENAI_API_KEY]' in read[2]) == (('read', 'success'), True)


def test_step_3_continues_a_chat_and_reports_an_error(
    open_step: OpenStep, project: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    open_step(3)

    chat(mocker, ['First.', 'Second.'], ['One?', 'Two?', 'Three?'], project)

    first, second, failed = capsys.readouterr().out.splitlines()
    assert (first, second) == ('First.', 'Second.')
    assert 'no step for model request 3' in failed


def test_step_3_ends_the_client_when_the_server_cannot_start(open_step: OpenStep, mocker: MockerFixture) -> None:
    open_step(3)
    client = importlib.import_module('client')
    mocker.patch.object(sys, 'argv', ['client.py', 'unknown', 'model'])
    mocker.patch('builtins.input', return_value='Hello?')

    with pytest.raises(SystemExit, match='The server ended'):
        asyncio.run(client.main())


@pytest.mark.parametrize('number', (3, 5, 8))
def test_command_line_of_each_step_starts_the_server(open_step: OpenStep, project: Path, number: int) -> None:
    folder = open_step(number)
    state = () if number < 5 else ('--state', project.parent / 'state')
    command = (sys.executable, '-m', 'coding_agent', 'openai', 'gpt-6.1-sol', '--root', project, *state)

    async def scenario() -> None:
        async with open_stdio_process(*command, cwd=folder) as client:
            assert [agent.id for agent in (await client.initialize()).agents] == ['coding']

    asyncio.run(scenario())


def test_step_4_asks_before_it_changes_a_file(
    open_step: OpenStep, project: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    open_step(4)
    steps: Steps = [
        ['ask_user', {'question': 'Which limit?'}],
        ['read', {'path': 'app.py'}],
        ['edit', {'input': EDIT}],
        ['write', {'path': 'app.py', 'content': ''}],
        'Changed.',
    ]

    chat(mocker, steps, ['Change the limit.', '2', 'yes', 'no'], project)

    assert capsys.readouterr().out == 'Changed.\n'
    assert (project / 'app.py').read_text() == 'limit = 2\n'


def test_step_5_continues_the_conversation_with_a_new_server(open_step: OpenStep, project: Path) -> None:
    open_step(5)
    model = ScriptedModel('I know it.', 'It is 17.')

    async def scenario() -> None:
        async with open_server(project, model) as client:
            first = await client.run('coding', 'The number is 17.')
        async with open_server(project, model) as client:
            await client.run('coding', 'Which number?', conversation_id=first.conversation_id)

    asyncio.run(scenario())

    assert 'The number is 17.' in str(model.requests[1])


def test_step_6_undoes_all_changes_of_the_last_prompt(
    open_step: OpenStep, project: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    open_step(6)
    steps: Steps = [
        ['write', {'path': 'app.py', 'content': 'limit = 2\n'}],
        ['write', {'path': 'notes.txt', 'content': 'new\n'}],
        'Changed.',
    ]

    chat(mocker, steps, ['Change the limit.', 'yes', 'yes', '/undo'], project, project.parent / 'state')

    changed, undone = capsys.readouterr().out.splitlines()
    assert (changed, "'paths': ['app.py', 'notes.txt']" in undone) == ('Changed.', True)
    assert (project / 'app.py').read_text() == 'limit = 1\n'


def test_step_7_runs_commands_and_reports_the_end_of_a_background_command(open_step: OpenStep, project: Path) -> None:
    open_step(7)
    model = ScriptedModel(
        [
            ('shell', {'command': 'echo now'}, 'shell-1'),
            ('shell_start', {'command': 'echo later', 'wait_seconds': 10}, 'start-1'),
        ],
        'Both run.',
        'Both ended.',
    )

    async def scenario() -> None:
        async with open_server(project, model) as client:
            paused = await client.run('coding', 'Run both.')
            answers = {'shell-1': ToolCallApproved(), 'start-1': ToolCallApproved()}
            await client.run('coding', answers=answers, conversation_id=paused.conversation_id)
            await client.wait_for_event('shell_job.report_queued')
            await client.run('coding', 'And now?', conversation_id=paused.conversation_id)

    asyncio.run(scenario())

    assert 'now\n' in get_results(model)[0][2]
    assert 'later' in str(model.requests[-1])


def test_step_8_asks_the_second_agent(open_step: OpenStep, project: Path) -> None:
    open_step(8)
    explorer = ScriptedModel(('read', {'path': 'app.py'}), 'The limit is 1.')
    model = ScriptedModel(
        ('task', {'profile': 'explorer', 'prompt': 'What is the limit?'}), 'It is 1.', models={'explorer': explorer}
    )

    async def scenario() -> None:
        async with open_server(project, model) as client:
            assert (await client.run('coding', 'What is the limit?')).output == 'It is 1.'

    asyncio.run(scenario())

    assert get_results(model) == [('task', 'success', 'The limit is 1.')]
    assert explorer.visible_tools[0] == {'read', 'glob', 'grep'}


def test_step_9_continues_a_long_conversation_with_a_summary(open_step: OpenStep, project: Path) -> None:
    open_step(9)
    model = ScriptedModel(('read', {'path': 'app.py'}), 'First.', 'SUMMARY', 'Second.')

    async def scenario() -> None:
        async with open_server(project, model) as client:
            started = await client.run('coding', 'alpha ' * 60_000)
            await client.run('coding', 'beta ' * 72_000, conversation_id=started.conversation_id)

    asyncio.run(scenario())

    last = str(model.requests[-1])
    assert ('SUMMARY' in last, 'alpha alpha' in last) == (True, False)
    assert r'<read-files>\napp.py\n</read-files>' in last


def test_step_10_decides_with_the_rules(open_step: OpenStep, project: Path) -> None:
    open_step(10)
    model = ScriptedModel(
        [
            ('write', {'path': 'docs/a.md', 'content': 'x'}, 'docs'),
            ('write', {'path': 'b.md', 'content': 'x'}, 'other'),
            ('shell_start', {'command': 'git push --dry-run', 'wait_seconds': 0}, 'push'),
        ]
    )

    async def scenario() -> None:
        async with open_server(project, model) as client:
            paused = await client.run('coding', 'Go.')
        assert paused.requests is not None
        assert [call.tool_call_id for call in paused.requests.calls] == ['other']

    asyncio.run(scenario())

    assert (project / 'docs/a.md').read_text() == 'x'


def test_step_11_gives_both_agents_the_rules_of_the_project(open_step: OpenStep, project: Path) -> None:
    open_step(11)
    (project / 'AGENTS.md').write_text('Use tabs.\n')
    explorer = ScriptedModel('Tabs.')
    model = ScriptedModel(
        ('task', {'profile': 'explorer', 'prompt': 'Tabs or spaces?'}), 'Tabs.', models={'explorer': explorer}
    )

    async def scenario() -> None:
        async with open_server(project, model) as client:
            await client.run('coding', 'Tabs or spaces?')

    asyncio.run(scenario())

    assert all('Use tabs.' in (used.instructions[0] or '') for used in (model, explorer))


def test_step_12_tests_the_agent_and_ends_with_the_example(open_step: OpenStep, tmp_path: Path) -> None:
    folder = open_step(12)

    asyncio.run(importlib.import_module('test_coding_agent').test_a_new_file_waits_for_the_approval(tmp_path))

    sources = {path.name: path.read_text(encoding='utf-8') for path in (EXAMPLES / 'coding_agent').glob('*.py')}
    built = {path.name: path.read_text(encoding='utf-8') for path in (folder / 'coding_agent').glob('*.py')}
    assert built == sources
