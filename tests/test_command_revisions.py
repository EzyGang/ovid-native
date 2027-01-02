import asyncio
from pathlib import Path

import pytest
from command_support import build_python_command

from ovid_native.command.models import WorkspaceCommandJobRequest, WorkspaceCommandRequest
from ovid_native.fff import FffFindRequest
from ovid_native.workspace.events import WorkspaceChangeEvent
from ovid_native.workspace.service import NativeWorkspaceSession


async def test_command_write_increases_revision_publishes_invalidate_and_reaches_fff(tmp_path: Path) -> None:
    (tmp_path / 'nested').mkdir()

    async with NativeWorkspaceSession(root=tmp_path) as session:
        events: list[WorkspaceChangeEvent] = []
        session.change_events.subscribe(events.append)
        await session.fff.wait_ready(timeout_seconds=10.0)
        written = await session.command.execute(WorkspaceCommandRequest(command='echo hi > new.txt'))
        failed = await session.command.execute(WorkspaceCommandRequest(command='exit 3', cwd='nested'))
        found = await session.fff.find(FffFindRequest(query='new.txt'))

    assert failed.exit_code == 3
    assert failed.workspace_revision == written.workspace_revision + 1
    assert [(event.operation, event.path, event.generation, event.revision) for event in events] == [
        ('invalidate', '.', 1, written.workspace_revision),
        ('invalidate', 'nested', 1, failed.workspace_revision),
    ]
    assert [match.path for match in found.matches] == ['new.txt']


async def test_cancelled_command_publishes_invalidate(tmp_path: Path) -> None:
    command = build_python_command('import time; time.sleep(30)')

    async with NativeWorkspaceSession(root=tmp_path) as session:
        events: list[WorkspaceChangeEvent] = []
        session.change_events.subscribe(events.append)
        task = asyncio.create_task(session.command.execute(WorkspaceCommandRequest(command=command)))
        await asyncio.sleep(0.3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert [(event.operation, event.path) for event in events] == [('invalidate', '.')]


async def test_job_end_increases_revision_and_publishes_one_invalidate(tmp_path: Path) -> None:
    (tmp_path / 'jobs').mkdir()

    async with NativeWorkspaceSession(root=tmp_path) as session:
        events: list[WorkspaceChangeEvent] = []
        before = await session.command.execute(WorkspaceCommandRequest(command='true'))
        session.change_events.subscribe(events.append)
        jobs = session.command_jobs
        started = await jobs.start(WorkspaceCommandJobRequest(command='echo hi > job.txt', cwd='jobs'))
        await jobs.wait(started.job_id, timeout_seconds=10)
        await jobs.poll(started.job_id)
        await jobs.list()
    revision = before.workspace_revision

    assert (tmp_path / 'jobs' / 'job.txt').read_text() == 'hi\n'
    assert [(event.operation, event.path, event.revision) for event in events] == [('invalidate', 'jobs', revision + 1)]


async def test_command_and_job_run_in_a_cwd_outside_the_root_and_invalidate_the_workspace(tmp_path: Path) -> None:
    root = tmp_path / 'root'
    outside = tmp_path / 'outside'
    root.mkdir()
    outside.mkdir()

    async with NativeWorkspaceSession(root=root) as session:
        events: list[WorkspaceChangeEvent] = []
        session.change_events.subscribe(events.append)
        result = await session.command.execute(WorkspaceCommandRequest(command='printf "%s" "$PWD"', cwd=str(outside)))
        jobs = session.command_jobs
        started = await jobs.start(WorkspaceCommandJobRequest(command='echo hi > job.txt', cwd=str(outside)))
        await jobs.wait(started.job_id, timeout_seconds=10)

    assert result.tail == str(outside.resolve())
    assert (outside / 'job.txt').read_text() == 'hi\n'
    assert [(event.operation, event.path) for event in events] == [('invalidate', '.'), ('invalidate', '.')]
