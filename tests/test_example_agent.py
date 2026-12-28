import asyncio
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from example_client import EXAMPLES, open_client, open_process
from git_support import HostileRepository, isolate_git
from ovid_core.errors import AgentRunError
from ovid_core.messages import AgentMessage, ToolReturnPart
from ovid_core.permissions import ApprovalMode
from ovid_core.runtime import ConversationId
from ovid_core.server import ConversationArguments
from ovid_core.testing import ScriptedModel
from ovid_core.tools import ToolCallApproved, ToolCallDenied, ToolCallReturned
from pydantic import JsonValue
from pytest_mock import MockerFixture

from coding_agent.undo import UndoCommand


# Each run of 6 characters occurs one time, so a test can find each part that a cut leaves.
SECRET = 'q7Rz2LmX9vKc4TfB8nWd1HsY6gJp3EaU'
EDIT = '*** Begin Patch\n*** Update File: app.py\n@@\n-limit = 1\n+limit = 2\n*** End Patch'


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / 'project'
    folder.mkdir()
    (folder / 'app.py').write_text('limit = 1\n')
    return folder


def get_tool_results(messages: tuple[AgentMessage, ...]) -> list[tuple[str, str, JsonValue]]:
    return [
        (part.tool_name, part.outcome, part.content)
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


def build_python_command(script: str) -> str:
    """Build a command that also runs on Windows, where `cat` and `sleep` can be missing."""
    return f'{shlex.quote(sys.executable)} -c {shlex.quote(script)}'


def test_agent_answers_a_question_about_a_file(tmp_path: Path, project: Path) -> None:
    (project / 'AGENTS.md').write_text('Use tabs.\n')
    model = ScriptedModel(('grep', {'pattern': 'limit'}), ('read', {'path': 'app.py'}), 'The limit is 1.')

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            result = await client.run('coding', 'What is the limit?')

        assert (result.output, result.requests) == ('The limit is 1.', None)

    asyncio.run(scenario())

    searched, read = get_tool_results(model.requests[-1])
    assert (searched[:2], read[:2]) == (('grep', 'success'), ('read', 'success'))
    assert 'app.py' in str(searched[2])
    assert 'limit = 1' in str(read[2])
    assert 'Use tabs.' in (model.instructions[0] or '')


def test_agent_knows_the_project_rules_and_the_repository_at_the_start_of_each_run(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    isolate_git(mocker)
    repository = HostileRepository(tmp_path / 'project')
    for name, rule in (('AGENTS.md', 'Use tabs.'), ('CLAUDE.md', 'Use UTC.'), ('docs/AGENTS.md', 'Use short words.')):
        path = repository.folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(rule)
    model = ScriptedModel(('read', {'path': 'notes.txt'}), 'One.', 'Two.')

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            await client.run('coding', 'Read the notes.')
            repository.configure({'filter.evil.clean': repository.program.as_posix()})
            await client.run('coding', 'Read them again.')

    asyncio.run(scenario())

    first, same, second = (instructions or '' for instructions in model.instructions)
    assert first == same
    assert all(text in first for text in ('Use tabs.', 'Use UTC.', '- docs/AGENTS.md', ' M notes.txt', 'First commit'))
    assert 'Use short words.' not in first
    assert 'Unknown. Its configuration can start programs.' in second
    assert not repository.marker.exists()


def test_edit_waits_for_the_approval_and_undo_restores_the_file(tmp_path: Path, project: Path) -> None:
    model = ScriptedModel(
        ('read', {'path': 'app.py'}),
        ('edit', {'input': EDIT}, 'edit-1'),
        'Done.',
        ('shell', {'command': 'true'}, 'check'),
        'Checked.',
    )
    app = project / 'app.py'

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            paused = await client.run('coding', 'Set the limit to 2.')
            assert paused.requests is not None
            assert [(call.tool_name, call.kind) for call in paused.requests.calls] == [('edit', 'approval')]
            assert app.read_text() == 'limit = 1\n'

            conversation_id = paused.conversation_id
            done = await client.run('coding', answers={'edit-1': ToolCallApproved()}, conversation_id=conversation_id)
            assert (done.output, app.read_text()) == ('Done.', 'limit = 2\n')

            await client.run('coding', 'Check it.', conversation_id=conversation_id)
            await client.run('coding', answers={'check': ToolCallApproved()}, conversation_id=conversation_id)

        # A second server on the same state folder stands for a restart.
        undo: JsonValue = {'conversation_id': str(conversation_id)}
        async with open_client(tmp_path, model) as client:
            app.write_text('limit = 3\n')
            conflict = await client.run_command('undo', undo)
            assert isinstance(conflict, dict)
            assert (conflict['conflicts'], app.read_text()) == (['app.py'], 'limit = 3\n')

            app.write_text('limit = 2\n')
            undone = await client.run_command('undo', undo)
            assert isinstance(undone, dict)
            assert (undone['paths'], undone['conflicts'], app.read_text()) == (['app.py'], [], 'limit = 1\n')

            nothing = await client.run_command('undo', undo)
            assert nothing == {'snapshot_id': None, 'paths': [], 'conflicts': []}

    asyncio.run(scenario())


def test_undo_refuses_a_run_without_a_complete_snapshot(tmp_path: Path, mocker: MockerFixture) -> None:
    hook = mocker.Mock(has_unfinished_run=mocker.Mock(return_value=True))
    undo = UndoCommand(root=tmp_path, store=mocker.Mock(), snapshots=mocker.Mock(), hook=hook)

    with pytest.raises(AgentRunError, match='The last run did not end yet'):
        asyncio.run(undo.undo_last_run(ConversationArguments(conversation_id=ConversationId.new())))


def test_denied_command_does_not_run(tmp_path: Path, project: Path) -> None:
    model = ScriptedModel(('shell', {'command': 'echo x > marker'}, 'shell-1'), 'Understood.')

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            paused = await client.run('coding', 'Create a marker.')
            answers = {'shell-1': ToolCallDenied(message='No marker.')}
            result = await client.run('coding', answers=answers, conversation_id=paused.conversation_id)

        assert result.output == 'Understood.'

    asyncio.run(scenario())

    assert get_tool_results(model.requests[-1]) == [('shell', 'denied', 'No marker.')]
    assert not (project / 'marker').exists()


@pytest.mark.parametrize(
    ('mode', 'asked', 'text'),
    (
        ('ask', {'edit', 'echo', 'restricted'}, 'limit = 1\n'),
        ('write', {'echo', 'restricted'}, 'limit = 2\n'),
    ),
)
def test_mode_and_rules_select_the_calls_that_ask(
    tmp_path: Path, project: Path, mode: ApprovalMode, asked: set[str], text: str
) -> None:
    model = ScriptedModel(
        ('read', {'path': 'app.py'}),
        [
            ('edit', {'input': EDIT}, 'edit'),
            ('write', {'path': 'docs/a.md', 'content': 'x'}, 'docs'),
            ('shell', {'command': 'git status --short'}, 'status'),
            ('shell', {'command': 'git push --dry-run'}, 'push'),
            ('shell', {'command': 'echo x'}, 'echo'),
            ('read', {'path': '~/.ssh/config'}, 'restricted'),
        ],
    )

    async def scenario() -> None:
        async with open_client(tmp_path, model, mode) as client:
            paused = await client.run('coding', 'Go.')

        assert paused.requests is not None
        assert {call.tool_call_id for call in paused.requests.calls} == asked

    asyncio.run(scenario())

    assert (project / 'app.py').read_text() == text
    assert (project / 'docs/a.md').read_text() == 'x'


def test_question_waits_for_the_answer_of_the_user(tmp_path: Path, project: Path) -> None:
    del project
    model = ScriptedModel(('ask_user', {'question': 'Which limit?'}, 'ask-1'), 'The limit becomes 5.')

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            paused = await client.run('coding', 'Change the limit.')
            assert paused.requests is not None
            assert [(call.tool_name, call.kind) for call in paused.requests.calls] == [('ask_user', 'question')]
            answers = {'ask-1': ToolCallReturned(value='5')}
            result = await client.run('coding', answers=answers, conversation_id=paused.conversation_id)

        assert result.output == 'The limit becomes 5.'

    asyncio.run(scenario())

    assert get_tool_results(model.requests[-1]) == [('ask_user', 'success', '5')]


def test_shell_reports_the_exit_code_and_a_timeout(tmp_path: Path, project: Path) -> None:
    model = ScriptedModel(
        [
            ('shell', {'command': 'echo out; echo err >&2; exit 3'}, 'fails'),
            (
                'shell',
                {'command': build_python_command('import time; time.sleep(30)'), 'timeout_seconds': 1},
                'sleeps',
            ),
        ],
        'Done.',
    )

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            paused = await client.run('coding', 'Go.')
            answers = {'fails': ToolCallApproved(), 'sleeps': ToolCallApproved()}
            await client.run('coding', answers=answers, conversation_id=paused.conversation_id)

    asyncio.run(scenario())

    assert get_tool_results(model.requests[-1]) == [
        ('shell', 'success', 'out\nerr\nCommand exited with code 3.'),
        ('shell', 'success', '(no output)\nCommand timed out after 1 seconds.'),
    ]


def test_background_command_waits_for_the_approval_and_reports(tmp_path: Path, project: Path) -> None:
    command = build_python_command('import time; print("up", flush=True); time.sleep(1); open("built", "w")')
    model = ScriptedModel(
        ('shell_start', {'command': command, 'wait_seconds': 10}, 'start-1'), 'It builds.', 'The build ended.'
    )

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            paused = await client.run('coding', 'Build it.')
            assert paused.requests is not None
            assert [(call.tool_name, call.kind) for call in paused.requests.calls] == [('shell_start', 'approval')]
            conversation_id = paused.conversation_id
            started = await client.run(
                'coding', answers={'start-1': ToolCallApproved()}, conversation_id=conversation_id
            )
            await client.wait_for_event('shell_job.report_queued')
            reported = await client.run('coding', conversation_id=conversation_id, continue_pending=True)

        assert (started.output, reported.output) == ('It builds.', 'The build ended.')

    asyncio.run(scenario())

    assert (project / 'built').exists()
    assert 'ended: exited, exit code 0' in str(model.requests[-1])


def test_known_secret_never_reaches_the_model_or_the_client(
    tmp_path: Path, project: Path, mocker: MockerFixture
) -> None:
    mocker.patch.dict(os.environ, {'OPENAI_API_KEY': SECRET})
    (project / '.env').write_text(f'key={SECRET}\n')
    # The output is longer than the limit of the tool, and one of these lines contains the cut.
    (project / 'keys.txt').write_text(f'{SECRET}\n' * 3_000)
    model = ScriptedModel(
        [
            ('read', {'path': '.env'}, 'read'),
            ('shell', {'command': 'echo "<$OPENAI_API_KEY>"'}, 'variable'),
            ('shell', {'command': build_python_command('print(open("keys.txt").read())')}, 'long'),
        ],
        f'The key is {SECRET}.',
    )

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            paused = await client.run('coding', 'Show the key.')
            answers = {'variable': ToolCallApproved(), 'long': ToolCallApproved()}
            result = await client.run('coding', answers=answers, conversation_id=paused.conversation_id)
            shown = f'{result.output}{result.messages}{client.events}'

        assert 'The key is [secret: OPENAI_API_KEY].' in shown
        assert SECRET not in shown

    asyncio.run(scenario())

    text = '\n'.join(str(content) for _, _, content in get_tool_results(model.requests[-1]))
    assert '[secret: OPENAI_API_KEY]' in text
    assert '<>' in text
    assert 'bytes omitted …]' in text
    assert not [SECRET[start : start + 6] for start in range(len(SECRET) - 5) if SECRET[start : start + 6] in text]


def test_long_conversation_continues_with_a_summary(tmp_path: Path, project: Path) -> None:
    model = ScriptedModel(('read', {'path': 'app.py'}), 'First.', 'SUMMARY', 'Second.', 'Third.')
    first = 'alpha ' * 60_000

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            started = await client.run('coding', first)
            await client.run('coding', 'beta ' * 72_000, conversation_id=started.conversation_id)
            await client.run('coding', 'Go on.', conversation_id=started.conversation_id)

        assert 'compaction.completed' in {getattr(event, 'event', None) for event in client.events}

    asyncio.run(scenario())

    assert len(model.requests) == 5
    for request in model.requests[3:]:
        assert r'<read-files>\napp.py\n</read-files>' in str(request)
        assert 'SUMMARY' in str(request)
        assert first not in str(request)


def test_background_agent_reads_and_reports(tmp_path: Path, project: Path) -> None:
    parent_ended = asyncio.Event()

    async def read_after_the_parent(_: tuple[AgentMessage, ...]) -> tuple[str, dict[str, JsonValue]]:
        await parent_ended.wait()
        return 'read', {'path': 'app.py'}

    explorer = ScriptedModel(read_after_the_parent, 'The limit is 1.')
    model = ScriptedModel(
        ('task', {'profile': 'explorer', 'prompt': 'Read app.py.', 'background': True}),
        'The explorer works.',
        'The explorer found the limit.',
        models={'explorer': explorer},
    )

    async def scenario() -> None:
        async with open_client(tmp_path, model) as client:
            started = await client.run('coding', 'Ask the explorer.')
            assert started.output == 'The explorer works.'
            parent_ended.set()
            await client.wait_for_event('child_run.report_queued')
            reported = await client.run('coding', conversation_id=started.conversation_id, continue_pending=True)

        assert reported.output == 'The explorer found the limit.'

    asyncio.run(scenario())

    assert 'The limit is 1.' in str(model.requests[-1])
    assert explorer.visible_tools == [{'read', 'glob', 'grep'}] * 2


def test_unreadable_project_rules_do_not_stop_the_agent(
    tmp_path: Path, project: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (project / 'AGENTS.md').write_bytes(b'\xff')

    async def scenario() -> None:
        async with open_client(tmp_path, ScriptedModel('Ready.')) as client:
            assert (await client.run('coding', 'Start.')).output == 'Ready.'

    asyncio.run(scenario())

    assert 'AGENTS.md' in caplog.text


def test_conversation_continues_in_a_new_process(tmp_path: Path, project: Path) -> None:
    arguments = (Path(__file__).with_name('example_process.py'), project, tmp_path / 'state')

    async def scenario() -> None:
        async with open_process(*arguments) as client:
            first = await client.run('coding', 'The number is 17.')
        async with open_process(*arguments) as client:
            second = await client.run('coding', 'Which number?', conversation_id=first.conversation_id)

        assert first.output == 'The number is 17.'
        assert second.output == 'The number is 17. | Which number?'

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ('provider', 'missing', 'reason'),
    (('openai', 'OPENAI_API_KEY', 'OPENAI_API_KEY'), ('opnai', '', "the provider 'opnai' is unknown")),
)
def test_command_line_names_the_reason_when_the_model_cannot_be_built(
    tmp_path: Path, project: Path, provider: str, missing: str, reason: str
) -> None:
    environment = {name: value for name, value in os.environ.items() if name != missing}
    refused = subprocess.run(
        (sys.executable, '-m', 'coding_agent', provider, 'model', '--root', project, '--state', tmp_path / 'state'),
        env={**environment, 'PYTHONPATH': str(EXAMPLES)},
        capture_output=True,
        text=True,
    )

    assert refused.returncode == 2
    assert reason in refused.stderr
    assert 'Traceback' not in refused.stderr


def test_command_line_serves_the_agent_with_the_key_of_the_environment(
    tmp_path: Path, project: Path, mocker: MockerFixture
) -> None:
    mocker.patch.dict(os.environ, {'OPENAI_API_KEY': SECRET})
    arguments = ('-m', 'coding_agent', 'openai', 'gpt-6.1-sol', '--root', project, '--state', tmp_path / 'state')

    async def scenario() -> None:
        async with open_process(*arguments) as client:
            initialized = await client.initialize()

        assert [agent.id for agent in initialized.agents] == ['coding']
        assert [command.id for command in initialized.commands] == [
            'undo',
            'shell-jobs-list',
            'shell-jobs-cancel',
            'shell-jobs-wait',
        ]

    asyncio.run(scenario())
