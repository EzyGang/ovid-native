import re
import shlex
import sys
from functools import partial
from pathlib import Path
from typing import cast

import pytest
from ovid_core.capabilities.integrations import CodeModeCapabilityConfig, ProviderCapability
from ovid_core.child_runs import ChildProfile, ChildRunCapability
from ovid_core.messages import AgentMessage, UserPromptPart
from ovid_core.permissions import BlockedCommand, CommandBlocklist, PermissionPolicy
from ovid_core.persistence import InMemoryConversationStore
from ovid_core.routing.models import ModelRef
from ovid_core.server import (
    AgentRegistration,
    ServerConfig,
    ServerEventHub,
    StdioCommandResultResponse,
    allow_parent_process,
    create_stdio_server,
)
from ovid_core.testing import ScriptedModel, StdioRequestError, open_stdio_client
from ovid_core.testing.models import ToolCallStep
from ovid_core.tools import ToolApproval
from pydantic import JsonValue
from shell_support import build_shell_agent, get_tool_returns, run_in_workspace

from ovid_native.shell.capability import ShellCapability
from ovid_native.shell.job_commands import build_shell_job_commands
from ovid_native.shell.jobs import ShellJobs
from ovid_native.shell.jobs_capability import ShellJobsCapability
from ovid_native.shell.models import OutputLimit, ShellJobNames
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.service import NativeWorkspaceSession


NEVER = ToolApproval(required=False)
BLOCKED = 'echo x > marker'
MARKER = BlockedCommand(
    description='writes a file with the name `marker`',
    matches=lambda command: any(redirect.target.text == 'marker' for redirect in command.redirects),
)


def fill_job_id(name: str, arguments: dict[str, JsonValue], messages: tuple[AgentMessage, ...]) -> ToolCallStep:
    [job_id] = set(re.findall(r'Started background command (\S+?)\.', str(messages)))
    return name, {**arguments, 'id': job_id}


@pytest.mark.parametrize('command', (BLOCKED, f"sudo -n bash -c '{BLOCKED}'", f'eval eval eval eval "{BLOCKED}"'))
def test_a_blocked_command_stays_blocked_in_each_place_that_can_run_it(tmp_path: Path, command: str) -> None:
    calls = (f'shell(command={command!r})', f'shell_start(command={command!r}, wait_seconds=0)')
    attempts = (f'try:\n    {call}\nexcept Exception as error:\n    errors.append(str(error))' for call in calls)
    script = '\n'.join(('errors = []', *attempts, 'errors'))
    child_model = ScriptedModel(('shell', {'command': command}), 'Child done.')
    model = ScriptedModel(
        ('shell', {'command': command}),
        ('shell_start', {'command': command, 'wait_seconds': 0}),
        ('task', {'profile': 'worker', 'prompt': 'Write it.'}),
        ('run_code', {'code': script}),
        ('shell', {'command': 'echo allowed'}),
        'Done.',
        models={'child': child_model},
    )
    policy = PermissionPolicy(workspace=tmp_path, mode='yolo', blocklist=CommandBlocklist(entries={'marker': MARKER}))

    async def scenario(workspace: NativeWorkspaceSession) -> list[str]:
        jobs = ShellJobs(workspace=workspace)
        shell = ShellCapability[None](approval=NEVER)
        child = await build_shell_agent(
            child_model, workspace, model=ModelRef(name='child'), capabilities=(shell,), permissions=policy
        )
        profile = ChildProfile(name='worker', description='Works.', agent=child)
        capabilities = (
            shell,
            ShellJobsCapability[None](jobs=jobs, approval=NEVER),
            ChildRunCapability[None](profiles=(profile,), store_for=lambda _: InMemoryConversationStore()),
            ProviderCapability[None](
                id='code-mode', description='Scripts.', config=CodeModeCapabilityConfig(tools='no_approval')
            ),
        )
        agent = await build_shell_agent(model, workspace, capabilities=capabilities, permissions=policy)
        result = await agent.run('Go.', deps=None)
        await jobs.aclose()
        assert jobs.list_jobs(result.conversation_id) == ()
        return [f'{part.outcome} {part.content}' for part in get_tool_returns(result.messages)]

    foreground, background, task, code, allowed = run_in_workspace(tmp_path, scenario)

    [child_result] = get_tool_returns(child_model.requests[-1])
    blocked = 'Command blocked by the command blocklist entry'
    assert foreground.startswith(f'denied {blocked}')
    assert background.startswith(f'denied {blocked}')
    assert (child_result.outcome, str(child_result.content).startswith(blocked)) == ('denied', True)
    assert 'Child done.' in task
    assert code.count(blocked) == 2
    assert allowed == 'success allowed\nCommand exited with code 0.'
    assert not (tmp_path / 'marker').exists()


def test_an_agent_starts_reads_lists_and_cancels_a_background_command(tmp_path: Path) -> None:
    names = ShellJobNames(start='run', status='jobs', output='read_job', cancel='stop', limit='two')
    wait = {'wait_seconds': 10}
    model = ScriptedModel(
        ('jobs', {}),
        ('run', {'command': "echo '0123456789abcdef' | tr -d x; exit 3", **wait}),
        partial(fill_job_id, 'read_job', wait),
        lambda messages: ('jobs', {'ids': [fill_job_id('', {}, messages)[1]['id']]}),
        partial(fill_job_id, 'stop', {}),
        ('read_job', {'id': 'nope'}),
        'Done.',
    )

    async def scenario(workspace: NativeWorkspaceSession) -> list[tuple[str, str, JsonValue]]:
        jobs = ShellJobs(workspace=workspace, names=names)
        capability = ShellJobsCapability[None](
            jobs=jobs, approval=NEVER, limit=OutputLimit(head_bytes=4, tail_bytes=4), max_wait_seconds=20
        )
        agent = await build_shell_agent(model, workspace, capabilities=(capability,))
        result = await agent.run('Go.', deps=None)
        await jobs.aclose()
        return [(part.tool_name, part.outcome, part.content) for part in get_tool_returns(result.messages)]

    empty, started, read, listed, stopped, unknown = run_in_workspace(tmp_path, scenario)

    [job_id] = re.findall(r'command (\S+?)\.', str(started[2]))[:1]
    assert model.visible_tools[0] == {'run', 'jobs', 'read_job', 'stop'}
    assert 'Use stop to stop a background command' in str(model.instructions[0])
    assert empty == ('jobs', 'success', 'This conversation has no background commands.')
    assert '0123\n[… 8 bytes omitted …]\ncdef' in f'{started[2]}{read[2]}'
    assert str(read[2]).endswith(f'Background command {job_id} ended: exited, exit code 3.')
    assert re.match(rf'{job_id}: exited, exit code 3, \d s, `echo', str(listed[2]))
    assert stopped[2] == f'Background command {job_id} had already ended: exited, exit code 3.'
    assert (unknown[0], unknown[1], 'Unknown background command nope' in str(unknown[2])) == (
        'read_job',
        'retried',
        True,
    )


def test_the_names_of_the_job_tools_come_from_the_service(tmp_path: Path) -> None:
    async def scenario(workspace: NativeWorkspaceSession) -> None:
        jobs = ShellJobs(workspace=workspace, names=ShellJobNames(status='shell_start'))
        with pytest.raises(WorkspaceConfigurationError, match='share a wire name'):
            ShellJobsCapability[None](jobs=jobs)

    run_in_workspace(tmp_path, scenario)


def test_a_client_lists_waits_for_and_cancels_the_background_commands(tmp_path: Path) -> None:
    def build_command(seconds: float) -> str:
        script = f'import time; print("up", flush=True); time.sleep({seconds}); print("built")'
        return shlex.join((sys.executable, '-c', script))

    model = ScriptedModel(
        [
            ('shell_start', {'command': build_command(1.5), 'wait_seconds': 10}),
            ('shell_start', {'command': build_command(60), 'wait_seconds': 0}),
            ('shell_start', {'command': build_command(60), 'wait_seconds': 0}),
            ('shell_start', {'command': 'exit 0', 'wait_seconds': 0}),
        ],
        'Started.',
        'Seen.',
    )

    async def scenario(workspace: NativeWorkspaceSession) -> None:
        events = ServerEventHub()
        jobs = ShellJobs(workspace=workspace, publish=events.publish, max_jobs=3)
        agent = await build_shell_agent(
            model, workspace, capabilities=(ShellJobsCapability[None](jobs=jobs, approval=NEVER),)
        )
        server = create_stdio_server(
            agents=(AgentRegistration(id='main', description='Main', agent=agent),),
            commands=build_shell_job_commands(jobs),
            authorize=allow_parent_process,
            events=events,
            report_sources=(jobs,),
        )
        async with open_stdio_client(server.run) as client:
            run = await client.run('main', 'Start.')
            conversation: dict[str, JsonValue] = {'conversation_id': str(run.conversation_id)}
            waited = await client.run_command('shell-jobs-wait', {**conversation, 'timeout_seconds': 10})
            listed = cast(
                dict[str, list[dict[str, JsonValue]]], await client.run_command('shell-jobs-list', conversation)
            )
            one = await client.run_command('shell-jobs-cancel', {**conversation, 'id': listed['jobs'][1]['id']})
            rest = await client.run_command('shell-jobs-cancel', {**conversation, 'all': True})
            with pytest.raises(StdioRequestError):
                await client.run_command('shell-jobs-cancel', conversation)
            reported = await client.run('main', conversation_id=run.conversation_id, continue_pending=True)

        assert any(isinstance(response, StdioCommandResultResponse) for response in client.responses)
        limit = 'This conversation has 3 running background commands, the max_jobs limit. Cancel one with shell_cancel'
        assert limit in str(get_tool_returns(run.messages)[-1].content)
        assert waited == {'ended': 1, 'running': 2, 'queued_reports': 1}
        assert [(job['state'], job['exit_code'], job['pty']) for job in listed['jobs']] == [
            ('exited', 0, False),
            ('running', None, False),
            ('running', None, False),
        ]
        assert (one, rest) == ({'cancelled': 1}, {'cancelled': 1})
        assert reported.output == 'Seen.'
        names = [getattr(event, 'event', None) for event in client.events]
        assert names.count('shell_job.started') == 3
        # A cancel gives a report to the model, but the client already knows it.
        assert names.count('shell_job.report_queued') == 1
        await jobs.aclose()

    run_in_workspace(tmp_path, scenario)

    prompts = [part for message in model.requests[-1] for part in message.parts if isinstance(part, UserPromptPart)]
    assert 'ended: exited, exit code 0' in str(prompts)
    assert 'built' in str(prompts)


def test_a_wait_is_longer_than_the_request_limit_of_the_server(tmp_path: Path) -> None:
    script = 'import time; print("up", flush=True); time.sleep(1.5)'
    command = shlex.join((sys.executable, '-c', script))
    model = ScriptedModel(('shell_start', {'command': command, 'wait_seconds': 10}), 'Started.')

    async def scenario(workspace: NativeWorkspaceSession) -> JsonValue:
        jobs = ShellJobs(workspace=workspace)
        capability = ShellJobsCapability[None](jobs=jobs, approval=NEVER)
        agent = await build_shell_agent(model, workspace, capabilities=(capability,))
        server = create_stdio_server(
            agents=(AgentRegistration(id='main', description='Main', agent=agent),),
            commands=build_shell_job_commands(jobs),
            authorize=allow_parent_process,
            config=ServerConfig(request_timeout_seconds=0.5),
        )
        async with open_stdio_client(server.run) as client:
            run = await client.run('main', 'Start.')
            arguments: dict[str, JsonValue] = {'conversation_id': str(run.conversation_id), 'timeout_seconds': 10}
            waited = await client.run_command('shell-jobs-wait', arguments)
        await jobs.aclose()
        return waited

    assert run_in_workspace(tmp_path, scenario) == {'ended': 1, 'running': 0, 'queued_reports': 0}


def test_a_server_without_background_commands_answers_the_same_commands(tmp_path: Path) -> None:
    async def scenario(workspace: NativeWorkspaceSession) -> None:
        agent = await build_shell_agent(ScriptedModel('Done.'), workspace)
        server = create_stdio_server(
            agents=(AgentRegistration(id='main', description='Main', agent=agent),),
            commands=build_shell_job_commands(None, prefix='jobs'),
            authorize=allow_parent_process,
        )
        async with open_stdio_client(server.run) as client:
            run = await client.run('main', 'Start.')
            conversation: dict[str, JsonValue] = {'conversation_id': str(run.conversation_id)}
            answers = [
                await client.run_command('jobs-list', conversation),
                await client.run_command('jobs-cancel', {**conversation, 'all': True}),
                await client.run_command('jobs-wait', {**conversation, 'timeout_seconds': 60}),
            ]

        assert answers == [{'jobs': []}, {'cancelled': 0}, {'ended': 0, 'running': 0, 'queued_reports': 0}]

    run_in_workspace(tmp_path, scenario)
