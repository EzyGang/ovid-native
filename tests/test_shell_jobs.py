import asyncio
import shlex
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
from ovid_core.artifacts import FileArtifactStore, get_artifact_id
from ovid_core.errors import ToolRetryError
from ovid_core.reports import ReportDelivery
from ovid_core.runtime import ConversationId
from ovid_core.runtime.events import CapabilityEvent
from pytest_mock import MockerFixture
from shell_support import SECRET, build_context, run_in_workspace

from ovid_native import _native
from ovid_native.command.engine import CommandEngine
from ovid_native.command.models import WorkspaceCommandJobRequest
from ovid_native.fff import FffFindRequest
from ovid_native.shell.errors import ShellJobError
from ovid_native.shell.job import ShellJob
from ovid_native.shell.jobs import ShellJobs
from ovid_native.shell.jobs_capability import ShellJobsCapability
from ovid_native.workspace.events import WorkspaceChangeEvent
from ovid_native.workspace.service import NativeWorkspaceSession


# One line, because a terminal command on Windows runs in `cmd.exe`, which ends a command at a line break.
HEARTBEAT = 'import time; [(open("beat", "a").write("x"), time.sleep(0.02)) for _ in iter(int, 1)]'


class Reports:
    """A report sink that keeps the texts and fails for `failing`."""

    def __init__(self, failing: ConversationId | None = None) -> None:
        self.texts: dict[ConversationId, str] = {}
        self._failing = failing

    async def __call__(self, conversation_id: ConversationId, content: str, *, urgent: bool = False) -> ReportDelivery:
        if conversation_id == self._failing:
            raise RuntimeError('sink failed')
        self.texts[conversation_id] = content
        return 'delivered'


def build_python_command(script: str, *, pty: bool = False) -> str:
    join = subprocess.list2cmdline if pty and sys.platform == 'win32' else shlex.join
    return join((sys.executable, '-c', script))


async def start(
    jobs: ShellJobs, command: str, conversation_id: ConversationId | None = None, *, pty: bool = False
) -> ShellJob:
    request = WorkspaceCommandJobRequest(command=command, pty=pty)
    return await jobs.start(build_context(conversation_id), request, wait_seconds=0)


def test_an_ended_command_saves_the_kept_output_and_gives_its_events(tmp_path: Path) -> None:
    artifacts = FileArtifactStore(tmp_path / 'artifacts', keep_for=timedelta(days=1))
    events: list[CapabilityEvent] = []

    async def scenario(workspace: NativeWorkspaceSession) -> None:
        jobs = ShellJobs(workspace=workspace, artifacts=artifacts, publish=events.append)
        job = await start(jobs, build_python_command('print("y\\n" * 550_000, end="")'))
        await jobs.read_output(job, wait_seconds=10)
        await jobs.aclose()

        assert (job.state, job.exit_code) == ('exited', 0)
        artifact = await artifacts.find_artifact(job.conversation_id, str(get_artifact_id(str(job.artifact))))
        assert artifact is not None
        head, _, tail = artifact.path.read_text(encoding='utf-8').partition('\n[… ')
        assert head.replace('\r', '').startswith('y\ny\n')
        assert tail.partition(' bytes omitted …]\n')[2].replace('\r', '').endswith('y\ny\n')
        assert [(event.event, event.capability_id, event.tool_name) for event in events] == [
            ('shell_job.started', 'ovid_native.shell_jobs', 'shell_start'),
            ('shell_job.finished', 'ovid_native.shell_jobs', 'shell_start'),
        ]
        assert [event.sequence for event in events] == [0, 1]

    run_in_workspace(tmp_path, scenario)


def test_a_failed_report_ends_its_command_and_the_other_commands_still_report(tmp_path: Path) -> None:
    async def scenario(workspace: NativeWorkspaceSession) -> None:
        jobs = ShellJobs(workspace=workspace)
        failing = await start(jobs, 'exit 0')
        reports = Reports(failing.conversation_id)
        jobs.bind_report(reports)
        other = await start(jobs, 'exit 0')
        later = await start(jobs, build_python_command('import time; time.sleep(1.5)'))
        await asyncio.gather(*(job.wait_for_end(15) for job in (failing, other, later)))

        assert [(job.state, job.ended.is_set()) for job in (failing, other, later)] == [('exited', True)] * 3
        assert list(reports.texts) == [other.conversation_id, later.conversation_id]
        assert not await jobs.cancel(failing)

    run_in_workspace(tmp_path, scenario)


def test_a_report_shows_the_end_of_the_output_without_a_secret(tmp_path: Path) -> None:
    async def scenario(workspace: NativeWorkspaceSession) -> str:
        jobs, reports = ShellJobs(workspace=workspace, report_chars=20), Reports()
        jobs.bind_report(reports)
        job = await start(jobs, f'echo {SECRET}; echo the last line; exit 3')
        await job.wait_for_end(10)
        return reports.texts[job.conversation_id].replace(job.id, '<id>')

    report = run_in_workspace(tmp_path, scenario)

    assert report.startswith('Background command <id> (`echo [secret: key]; echo the last line; exit 3`) ended: exited')
    assert report.endswith('ey]\nthe last line\n')
    assert SECRET not in report


def test_a_failed_save_does_not_stop_the_report_and_a_failed_start_adds_no_command(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    artifacts = FileArtifactStore(tmp_path / 'artifacts', keep_for=timedelta(days=1))
    mocker.patch.object(artifacts, 'write_artifact', side_effect=OSError('disk full'))

    async def scenario(workspace: NativeWorkspaceSession) -> str:
        jobs, reports = ShellJobs(workspace=workspace, artifacts=artifacts), Reports()
        jobs.bind_report(reports)
        with pytest.raises(ShellJobError, match='cannot resolve command cwd'):
            await jobs.start(
                build_context(), WorkspaceCommandJobRequest(command='exit 0', cwd='missing'), wait_seconds=0
            )
        job = await start(jobs, 'echo built')
        await job.wait_for_end(10)
        return reports.texts[job.conversation_id]

    assert run_in_workspace(tmp_path, scenario).endswith('built\n\n\nThe full output could not be saved: disk full.')


@pytest.mark.parametrize('pty', (False, True))
def test_a_cancel_during_the_start_stops_the_command(tmp_path: Path, mocker: MockerFixture, pty: bool) -> None:
    beat = tmp_path / 'beat'
    launched = threading.Event()

    async def scenario(workspace: NativeWorkspaceSession) -> None:
        engine = workspace.command_jobs
        native = engine._jobs

        def start_slowly(request: _native.NativeCommandJobRequest) -> _native.NativeCommandJobSnapshot:
            snapshot = native.start(request)
            launched.set()
            time.sleep(0.5)
            return snapshot

        mocker.patch.object(engine, '_jobs', mocker.Mock(wraps=native, start=start_slowly))
        jobs = ShellJobs(workspace=workspace)
        conversation_id = ConversationId.new()
        starting = asyncio.create_task(start(jobs, build_python_command(HEARTBEAT, pty=pty), conversation_id, pty=pty))
        while not launched.is_set() or not beat.exists():
            await asyncio.sleep(0.01)

        starting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await starting
        size = beat.stat().st_size
        await asyncio.sleep(0.3)

        assert beat.stat().st_size == size
        assert [job.status for job in await engine.list()] == ['killed']
        assert jobs.list_jobs(conversation_id) == ()

    run_in_workspace(tmp_path, scenario)


def test_a_cancel_of_a_command_that_already_exited_keeps_its_result(tmp_path: Path) -> None:
    async def scenario(workspace: NativeWorkspaceSession) -> None:
        jobs, reports = ShellJobs(workspace=workspace), Reports()
        jobs.bind_report(reports)
        job = await start(jobs, 'echo result; exit 3')
        while (await jobs.read_output(job))[0].status == 'running':
            await asyncio.sleep(0.01)

        cancelled = await jobs.cancel(job)

        assert (cancelled, job.state, job.exit_code) == (False, 'exited', 3)
        assert 'ended: exited, exit code 3' in reports.texts[job.conversation_id]
        assert '\n\nresult\n' in reports.texts[job.conversation_id]

    run_in_workspace(tmp_path, scenario)


def test_a_cancel_of_a_command_that_does_not_stop_fails_after_a_limited_wait(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    async def scenario(workspace: NativeWorkspaceSession) -> None:
        jobs = ShellJobs(workspace=workspace)
        job = await start(jobs, build_python_command(HEARTBEAT))
        mocker.patch.object(CommandEngine, 'signal')
        waits = mocker.patch.object(ShellJob, 'wait_for_end')

        with pytest.raises(ShellJobError, match=f'Background command {job.id} is still running'):
            await jobs.cancel(job)

        assert sum(call.args[0] for call in waits.await_args_list) == 10

    run_in_workspace(tmp_path, scenario)


def test_the_service_forgets_the_oldest_ended_commands_and_keeps_the_running_ones(tmp_path: Path) -> None:
    async def scenario(workspace: NativeWorkspaceSession) -> None:
        jobs = ShellJobs(workspace=workspace, max_ended_jobs=1)
        conversation_id = ConversationId.new()
        running = await start(jobs, build_python_command(HEARTBEAT), conversation_id)
        first = await start(jobs, 'exit 0', conversation_id)
        second = await start(jobs, 'exit 0', conversation_id)
        await asyncio.gather(first.wait_for_end(10), second.wait_for_end(10))
        while len(jobs.list_jobs(conversation_id)) > 2:
            await asyncio.sleep(0.01)

        assert jobs.list_jobs(conversation_id) == (running, second)
        with pytest.raises(ToolRetryError, match=f'commands of this conversation: {running.id}, {second.id}'):
            jobs.find_job(conversation_id, first.id)
        with pytest.raises(ToolRetryError, match='commands of this conversation: none'):
            jobs.find_job(ConversationId.new(), running.id)
        await jobs.aclose()

    run_in_workspace(tmp_path, scenario)


@pytest.mark.parametrize('kind', ('job', 'terminal', 'left by an ended command'))
def test_no_command_survives_the_service_and_no_new_one_starts(tmp_path: Path, kind: str) -> None:
    beat = tmp_path / 'beat'

    async def scenario(workspace: NativeWorkspaceSession) -> None:
        jobs, reports = ShellJobs(workspace=workspace), Reports()
        jobs.bind_report(reports)
        command = build_python_command(HEARTBEAT, pty=kind == 'terminal')
        ended = kind == 'left by an ended command'
        job = await start(jobs, f'{command} & exit 0' if ended else command, pty=kind == 'terminal')
        if ended:
            await job.wait_for_end(10)
        while not beat.exists():
            await asyncio.sleep(0.02)
        reports.texts.clear()

        await jobs.aclose()
        size = beat.stat().st_size
        await asyncio.sleep(0.3)

        assert beat.stat().st_size == size
        assert (job.state, job.ended.is_set()) == ('exited' if ended else 'killed', True)
        assert reports.texts == {}
        with pytest.raises(ShellJobError, match='no new background command can start'):
            await start(jobs, 'exit 0')

    run_in_workspace(tmp_path, scenario)


def test_the_end_of_a_block_closes_a_service_without_commands(tmp_path: Path) -> None:
    async def scenario(workspace: NativeWorkspaceSession) -> None:
        async with ShellJobs(workspace=workspace) as jobs:
            pass
        with pytest.raises(ShellJobError, match='no new background command can start'):
            await start(jobs, 'exit 0')

    run_in_workspace(tmp_path, scenario)


def test_a_change_of_a_background_command_reaches_the_workspace_of_the_agent(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    (project / 'sub').mkdir(parents=True)
    events: list[WorkspaceChangeEvent] = []

    async def scenario(agent: NativeWorkspaceSession) -> list[str]:
        own = NativeWorkspaceSession(root=project)
        jobs = ShellJobs(workspace=own)
        agent.change_events.subscribe(events.append)
        await agent.fff.wait_ready(timeout_seconds=10)
        # The agent binds its capability for each child too, and its session must report a change one time.
        for _ in range(2):
            ShellJobsCapability[None](jobs=jobs)._contribute(agent)

        job = await jobs.start(
            build_context(), WorkspaceCommandJobRequest(command='echo x > made.txt', cwd='sub'), wait_seconds=0
        )
        while (await jobs.read_output(job))[0].status == 'running':
            await asyncio.sleep(0.01)
        found = await agent.fff.find(FffFindRequest(query='made.txt'))
        await jobs.aclose()
        await own.close()
        return [match.path for match in found.matches]

    assert run_in_workspace(project, scenario) == ['sub/made.txt']
    assert [(event.path, event.operation, event.revision) for event in events] == [('sub', 'invalidate', 2)]
