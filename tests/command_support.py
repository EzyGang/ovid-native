import asyncio
import ctypes
import os
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from ovid_native.workspace.models import WorkspaceCommandJobsProvider
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession


def build_python_command(script: str, *options: str, pty: bool = False) -> str:
    """Build a command that also runs on Windows, where `cat` and `sleep` can be missing.

    A job on a pseudoterminal runs through `cmd.exe` there, which has other quotes than the embedded shell.
    """
    join = subprocess.list2cmdline if pty and sys.platform == 'win32' else shlex.join
    return join((sys.executable, *options, '-c', script))


def create_command_session(root: Path, *, state_dir: Path | None = None) -> NativeWorkspaceSession:
    operations = frozenset((WorkspaceOperation.COMMAND, WorkspaceOperation.COMMAND_JOBS))
    return NativeWorkspaceSession(root=root, state_dir=state_dir, enabled_operations=operations)


async def read_until(jobs: WorkspaceCommandJobsProvider, job_id: int, pattern: str, *, strip_ansi: bool = False) -> str:
    """Return the output of a job as soon as `pattern` is in it."""
    output = ''
    offset = 0
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        snapshot = await jobs.poll(job_id, offset=offset, strip_ansi=strip_ansi)
        output += snapshot.head + snapshot.tail
        offset = snapshot.next_offset
        if re.search(pattern, output):
            return output
        await asyncio.sleep(0.05)
    raise AssertionError(f'{pattern!r} did not appear in {output!r}')


def wait_for(condition: Callable[[], bool], *, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def has_ended_within(pids: Iterable[int], *, seconds: float) -> bool:
    remaining = tuple(pids)
    return wait_for(lambda: not any(is_alive(pid) for pid in remaining), seconds=seconds)


def is_alive(pid: int) -> bool:
    if sys.platform == 'win32':
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x00100000, False, pid)
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel.CloseHandle(handle)
    if sys.platform == 'linux':
        try:
            state = Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[0]
        except FileNotFoundError, ProcessLookupError:
            return False
        return state not in {'Z', 'X'}
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True
