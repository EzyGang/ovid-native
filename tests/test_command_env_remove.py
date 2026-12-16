import asyncio
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from ovid_native.command.models import WorkspaceCommandJobRequest, WorkspaceCommandRequest
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession


_NAMES = ('OVID_TEST_SECRET', 'OVID_TEST_BOTH', 'OVID_TEST_KEPT')
# cmd.exe ends a quoted argument at an inner double quote and then reads `|` as a pipe, so the script has neither.
_SCRIPT = f"import os; print(':'.join(os.environ.get(name, '-') for name in {_NAMES!r}))"


# Terminal jobs run through cmd.exe on Windows. Foreground runs and job shells use the Bash-compatible shell everywhere.
def _build_command(path: str) -> str:
    arguments = (sys.executable, '-c', _SCRIPT)
    if path == 'terminal' and sys.platform == 'win32':
        return subprocess.list2cmdline(arguments)
    return shlex.join(arguments)


async def _run(session: NativeWorkspaceSession, path: str, fields: dict[str, object]) -> str:
    if path == 'foreground':
        result = await session.command.execute(WorkspaceCommandRequest.model_validate(fields))
        return result.head + result.tail
    jobs = session.command_jobs
    started = await jobs.start(WorkspaceCommandJobRequest.model_validate({**fields, 'pty': path == 'terminal'}))
    finished = await jobs.wait(started.job_id, timeout_seconds=15, strip_ansi=True)
    return finished.head + finished.tail


@pytest.mark.parametrize('path', ('foreground', 'shell', 'terminal'))
def test_env_remove_hides_inherited_names_and_env_wins(tmp_path: Path, mocker: MockerFixture, path: str) -> None:
    mocker.patch.dict(os.environ, dict.fromkeys(_NAMES, 'inherited'))
    fields = {
        'command': _build_command(path),
        'env': {'OVID_TEST_BOTH': 'explicit'},
        'env_remove': ('OVID_TEST_SECRET', 'OVID_TEST_BOTH'),
    }

    async def run() -> str:
        operations = frozenset((WorkspaceOperation.COMMAND, WorkspaceOperation.COMMAND_JOBS))
        session = NativeWorkspaceSession(root=tmp_path, enabled_operations=operations)
        try:
            return await _run(session, path, fields)
        finally:
            await session.close()

    assert '-:explicit:inherited' in asyncio.run(run())
