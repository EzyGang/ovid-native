import asyncio
import shlex
import sys
from pathlib import Path

import pytest

from ovid_native.command.models import WorkspaceCommandJobRequest, WorkspaceCommandRequest
from ovid_native.fff import FffFindRequest
from ovid_native.workspace.events import WorkspaceChangeEvent
from ovid_native.workspace.service import NativeWorkspaceSession


def test_command_write_increases_revision_publishes_invalidate_and_reaches_fff(tmp_path: Path) -> None:
    (tmp_path / 'nested').mkdir()

    async def run() -> None:
        session = NativeWorkspaceSession(root=tmp_path)
        events: list[WorkspaceChangeEvent] = []
        subscription = session.change_events.subscribe(events.append)
        try:
            await session.fff.wait_ready(timeout_seconds=10.0)
            written = await session.command.execute(WorkspaceCommandRequest(command='echo hi > new.txt'))
            failed = await session.command.execute(WorkspaceCommandRequest(command='exit 3', cwd='nested'))
            found = await session.fff.find(FffFindRequest(query='new.txt'))
        finally:
            subscription.close()
            await session.close()

        assert failed.exit_code == 3
        assert failed.workspace_revision == written.workspace_revision + 1
        assert [(event.operation, event.path, event.generation, event.revision) for event in events] == [
            ('invalidate', '.', 1, written.workspace_revision),
            ('invalidate', 'nested', 1, failed.workspace_revision),
        ]
        assert [match.path for match in found.matches] == ['new.txt']

    asyncio.run(run())


def test_cancelled_command_publishes_invalidate(tmp_path: Path) -> None:
    command = shlex.join((sys.executable, '-c', 'import time; time.sleep(30)'))

    async def run() -> list[WorkspaceChangeEvent]:
        session = NativeWorkspaceSession(root=tmp_path)
        events: list[WorkspaceChangeEvent] = []
        session.change_events.subscribe(events.append)
        try:
            task = asyncio.create_task(session.command.execute(WorkspaceCommandRequest(command=command)))
            await asyncio.sleep(0.3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            await session.close()
        return events

    events = asyncio.run(run())

    assert [(event.operation, event.path) for event in events] == [('invalidate', '.')]


def test_job_end_increases_revision_and_publishes_one_invalidate(tmp_path: Path) -> None:
    (tmp_path / 'jobs').mkdir()

    async def run() -> tuple[int, list[WorkspaceChangeEvent]]:
        session = NativeWorkspaceSession(root=tmp_path)
        events: list[WorkspaceChangeEvent] = []
        try:
            before = await session.command.execute(WorkspaceCommandRequest(command='true'))
            session.change_events.subscribe(events.append)
            jobs = session.command_jobs
            started = await jobs.start(WorkspaceCommandJobRequest(command='echo hi > job.txt', cwd='jobs'))
            await jobs.wait(started.job_id, timeout_seconds=10)
            await jobs.poll(started.job_id)
            await jobs.list()
        finally:
            await session.close()
        return before.workspace_revision, events

    revision, events = asyncio.run(run())

    assert (tmp_path / 'jobs' / 'job.txt').read_text() == 'hi\n'
    assert [(event.operation, event.path, event.revision) for event in events] == [('invalidate', 'jobs', revision + 1)]


def test_command_and_job_run_in_a_cwd_outside_the_root_and_invalidate_the_workspace(tmp_path: Path) -> None:
    root = tmp_path / 'root'
    outside = tmp_path / 'outside'
    root.mkdir()
    outside.mkdir()

    async def run() -> tuple[str, list[WorkspaceChangeEvent]]:
        session = NativeWorkspaceSession(root=root)
        events: list[WorkspaceChangeEvent] = []
        session.change_events.subscribe(events.append)
        try:
            result = await session.command.execute(
                WorkspaceCommandRequest(command='printf "%s" "$PWD"', cwd=str(outside))
            )
            jobs = session.command_jobs
            started = await jobs.start(WorkspaceCommandJobRequest(command='echo hi > job.txt', cwd=str(outside)))
            await jobs.wait(started.job_id, timeout_seconds=10)
        finally:
            await session.close()
        return result.tail, events

    cwd, events = asyncio.run(run())

    assert cwd == str(outside.resolve())
    assert (outside / 'job.txt').read_text() == 'hi\n'
    assert [(event.operation, event.path) for event in events] == [('invalidate', '.'), ('invalidate', '.')]
