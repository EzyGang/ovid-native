import asyncio
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ovid_native.command.models import WorkspaceCommandRequest
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession


# The shell and its coprocess each wait in a system call for the output of the other one.
_BLOCKED = ': > started; coproc { read -r a; read -r b; }; read -r c <&"${COPROC[0]}"'


def test_here_document_can_be_larger_than_a_pipe(tmp_path: Path) -> None:
    text = ('x' * 99 + '\n') * 2_000
    count = shlex.join((sys.executable, '-c', 'import sys; print(len(sys.stdin.read()))'))

    async def run() -> None:
        session = _create_session(tmp_path)
        try:
            result = await session.command.execute(
                WorkspaceCommandRequest(command=f"{count} <<'E'\n{text}E", timeout_seconds=30)
            )
        finally:
            await session.close()

        assert (result.exit_code, result.tail.strip()) == (0, '200000')

    asyncio.run(run())


@pytest.mark.parametrize(
    'command',
    (
        _BLOCKED,
        'while true; do :; done',
        '(while true; do :; done) | read -r a',
    ),
    ids=('system-call', 'loop', 'subshell-loop'),
)
def test_timeout_returns_the_output_of_a_shell_that_does_not_end(tmp_path: Path, command: str) -> None:
    async def run() -> None:
        session = _create_session(tmp_path)
        started = time.monotonic()
        try:
            result = await session.command.execute(
                WorkspaceCommandRequest(command=f'echo before; {command}', timeout_seconds=1, max_head_bytes=7)
            )
        finally:
            await session.close()

        assert time.monotonic() - started < 2.5
        assert (result.timed_out, result.exit_code, result.head) == (True, None, 'before\n')

    asyncio.run(run())


def test_cancel_returns_while_the_shell_stays_blocked(tmp_path: Path) -> None:
    async def run() -> None:
        session = _create_session(tmp_path)
        try:
            task = asyncio.create_task(session.command.execute(WorkspaceCommandRequest(command=_BLOCKED)))
            while not (tmp_path / 'started').exists():
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.2)
            cancelled = time.monotonic()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            latency = time.monotonic() - cancelled
            following = await session.command.execute(WorkspaceCommandRequest(command='echo next'))
        finally:
            await session.close()

        assert latency < 1
        assert following.tail == 'next\n'

    asyncio.run(run())


def test_host_exits_while_a_shell_stays_blocked(tmp_path: Path) -> None:
    script = f"""
import asyncio
from pathlib import Path
from ovid_native.command.models import WorkspaceCommandRequest
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession

async def run():
    session = NativeWorkspaceSession(root=Path({str(tmp_path)!r}), enabled_operations=frozenset(WorkspaceOperation))
    result = await session.command.execute(WorkspaceCommandRequest(command={_BLOCKED!r}, timeout_seconds=1))
    print(result.timed_out)
    await session.close()

asyncio.run(run())
"""

    completed = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=30)

    assert (completed.returncode, completed.stdout) == (0, 'True\n'), completed.stderr


def test_recursion_stops_at_the_task_limit_while_another_command_runs(tmp_path: Path) -> None:
    # Each level of the prompt expands two more prompts, so the recursion never ends below the limit.
    recursion = "PS4='$(echo x; echo y)'; set -x; echo after"

    async def run() -> None:
        session = _create_session(tmp_path)
        try:
            runaway = asyncio.create_task(
                session.command.execute(
                    WorkspaceCommandRequest(command=recursion, timeout_seconds=3, max_head_bytes=1_024)
                )
            )
            await asyncio.sleep(1)
            following = await session.command.execute(
                WorkspaceCommandRequest(
                    command='for i in {1..50}; do echo $i | (read -r a; echo $a); done | '
                    '(while read -r b; do last=$b; done; echo $last)',
                    timeout_seconds=30,
                )
            )
            assert not runaway.done()
            stopped = await runaway
        finally:
            await session.close()

        assert (following.exit_code, following.tail) == (0, '50\n')
        assert stopped.timed_out
        assert stopped.head.startswith('ovid-native: a command can run at most 256 shell tasks at the same time\n')

    asyncio.run(run())


@pytest.mark.skipif(sys.platform != 'darwin', reason='only macOS has a small fixed limit of threads for each process')
def test_command_without_free_threads_fails_and_a_later_command_runs(tmp_path: Path) -> None:
    script = f"""
import threading
from ovid_native import _native

def run():
    cancellation = _native.NativeCommandCancellation()
    request = _native.NativeCommandRequest(
        'echo a | (read -r b; echo "$b")', None, [], [], 5, 1024, 0, cancellation, None, None, 1
    )
    try:
        return _native.execute_command(workspace, request)[1]
    except _native.NativeCommandExecutionError as error:
        return str(error)

workspace = _native.create_workspace({str(tmp_path)!r})
threading.stack_size(65_536)
releases = []
try:
    while True:
        release = threading.Event()
        thread = threading.Thread(target=release.wait, daemon=True)
        thread.start()
        releases.append((release, thread))
except RuntimeError:
    pass
print(repr(run()))
for _ in range(12):
    release, thread = releases.pop()
    release.set()
    thread.join()
    run()
print(repr(run()))
"""

    completed = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=60)

    assert completed.returncode == 0, completed.stderr
    failed, succeeded = completed.stdout.splitlines()
    assert 'cannot start a thread' in failed
    assert succeeded == repr('a\n')
    assert 'panicked' not in completed.stderr


def _create_session(root: Path) -> NativeWorkspaceSession:
    return NativeWorkspaceSession(root=root, enabled_operations=frozenset((WorkspaceOperation.COMMAND,)))
