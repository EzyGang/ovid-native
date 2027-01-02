from pathlib import Path

from command_support import build_python_command, read_until

from ovid_native.command.models import WorkspaceCommandJobRequest, WorkspaceCommandJobSnapshot
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession


async def test_pty_job_sees_a_terminal(tmp_path: Path) -> None:
    finished = await _run_to_end(tmp_path, 'import sys; print(sys.stdin.isatty(), sys.stdout.isatty())')

    assert 'True True' in finished.head + finished.tail
    assert (finished.status, finished.exit_code) == ('exited', 0)


async def test_pty_write_answers_input(tmp_path: Path) -> None:
    async with _create_session(tmp_path) as session:
        jobs = session.command_jobs
        started = await jobs.start(_build_request('print("ready", flush=True); print(input().upper())'))
        await read_until(jobs, started.job_id, 'ready', strip_ansi=True)
        await jobs.write(started.job_id, 'ovid\r')
        finished = await jobs.wait(started.job_id, timeout_seconds=15, strip_ansi=True)

    assert 'OVID' in finished.head + finished.tail


async def test_pty_resize_changes_terminal_size(tmp_path: Path) -> None:
    script = (
        'import os; size = os.get_terminal_size(); print(f"size {size.columns}x{size.lines}", flush=True); input(); '
        'size = os.get_terminal_size(); print(f"size {size.columns}x{size.lines}")'
    )

    async with _create_session(tmp_path) as session:
        jobs = session.command_jobs
        started = await jobs.start(_build_request(script, cols=100, rows=30))
        before = await read_until(jobs, started.job_id, 'size 100x30', strip_ansi=True)
        await jobs.resize(started.job_id, cols=132, rows=43)
        await jobs.write(started.job_id, '\r')
        finished = await jobs.wait(started.job_id, timeout_seconds=15, strip_ansi=True)

    assert 'size 100x30' in before
    assert 'size 132x43' in finished.head + finished.tail


async def test_pty_job_keeps_quotes_cwd_env_and_native_exit_code(tmp_path: Path) -> None:
    nested = tmp_path / 'nested'
    nested.mkdir()
    script = 'import os, sys; print("quoted", os.getcwd(), os.environ["CUSTOM"]); sys.exit(7)'

    finished = await _run_to_end(tmp_path, script, cwd='nested', env={'CUSTOM': 'value'})

    assert f'quoted {nested.resolve()} value' in finished.head + finished.tail
    assert (finished.status, finished.exit_code) == ('exited', 7)


async def test_pty_interrupt_stops_the_foreground_program(tmp_path: Path) -> None:
    async with _create_session(tmp_path) as session:
        jobs = session.command_jobs
        started = await jobs.start(_build_request('import time; print("ready", flush=True); time.sleep(60)'))
        await read_until(jobs, started.job_id, 'ready', strip_ansi=True)
        await jobs.signal(started.job_id, 'interrupt')
        finished = await jobs.wait(started.job_id, timeout_seconds=15)

    assert finished.status == 'exited'
    assert finished.exit_code != 0


def _create_session(root: Path) -> NativeWorkspaceSession:
    return NativeWorkspaceSession(root=root, enabled_operations=frozenset((WorkspaceOperation.COMMAND_JOBS,)))


def _build_request(
    script: str, *, cols: int = 400, rows: int = 40, **fields: str | dict[str, str]
) -> WorkspaceCommandJobRequest:
    return WorkspaceCommandJobRequest.model_validate(
        {'command': build_python_command(script, pty=True), 'pty': True, 'cols': cols, 'rows': rows, **fields}
    )


async def _run_to_end(root: Path, script: str, **fields: str | dict[str, str]) -> WorkspaceCommandJobSnapshot:
    async with _create_session(root) as session:
        jobs = session.command_jobs
        started = await jobs.start(_build_request(script, **fields))
        return await jobs.wait(started.job_id, timeout_seconds=15, strip_ansi=True)
