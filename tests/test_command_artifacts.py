import asyncio
import shlex
import stat
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from ovid_native.command.models import WorkspaceCommandRequest, WorkspaceCommandResult
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession


_LINES = 403_300
_SCRIPT = f"import sys; sys.stdout.buffer.write(b''.join(b'line %07d\\n' % index for index in range({_LINES})))"
_PRINTED = b''.join(b'line %07d\n' % index for index in range(_LINES))


def test_command_writes_full_output_to_artifact_and_keeps_preview(tmp_path: Path) -> None:
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    artifact = tmp_path / 'output.txt'

    with_artifact = asyncio.run(_execute(workspace, artifact_path=str(artifact)))
    without_artifact = asyncio.run(_execute(workspace))

    assert len(_PRINTED) > 5 * 1024 * 1024
    assert artifact.read_bytes() == _PRINTED
    if sys.platform != 'win32':
        assert stat.S_IMODE(artifact.stat().st_mode) == 0o600
    assert (with_artifact.artifact_bytes, with_artifact.artifact_dropped_bytes) == (len(_PRINTED), 0)
    assert (with_artifact.head, with_artifact.tail, with_artifact.omitted_bytes) == (
        without_artifact.head,
        without_artifact.tail,
        without_artifact.omitted_bytes,
    )
    assert with_artifact.head == _PRINTED[:8_192].decode()
    assert with_artifact.omitted_bytes == len(_PRINTED) - 24_576
    assert (without_artifact.artifact_bytes, without_artifact.artifact_dropped_bytes) == (0, 0)


def test_command_artifact_stops_at_its_limit_and_counts_dropped_bytes(tmp_path: Path) -> None:
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    artifact = tmp_path / 'output.txt'

    result = asyncio.run(_execute(workspace, artifact_path=str(artifact), max_artifact_bytes=1_048_576))

    assert artifact.read_bytes() == _PRINTED[:1_048_576]
    assert (result.artifact_bytes, result.artifact_dropped_bytes) == (1_048_576, len(_PRINTED) - 1_048_576)


def test_command_writes_no_artifact_for_output_within_the_limit(tmp_path: Path) -> None:
    artifact = tmp_path / 'output.txt'

    result = asyncio.run(_execute(tmp_path, command='printf small', artifact_path=str(artifact)))

    assert result.head == 'small'
    assert (result.artifact_bytes, result.artifact_dropped_bytes) == (0, 0)
    assert not artifact.exists()


@pytest.mark.parametrize('name', ('missing/output.txt', 'existing.txt'))
def test_command_keeps_its_result_when_the_artifact_cannot_be_written(tmp_path: Path, name: str) -> None:
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    (tmp_path / 'existing.txt').write_text('kept')

    result = asyncio.run(_execute(workspace, artifact_path=str(tmp_path / name)))

    assert result.exit_code == 0
    assert result.head == _PRINTED[:8_192].decode()
    assert result.tail == _PRINTED[-16_384:].decode()
    assert result.omitted_bytes == len(_PRINTED) - 24_576
    assert (result.artifact_bytes, result.artifact_dropped_bytes) == (0, 0)
    assert result.artifact_error is not None
    assert result.artifact_error.startswith('cannot write the command output file: ')
    assert str(tmp_path) not in result.artifact_error
    assert (tmp_path / 'existing.txt').read_text() == 'kept'
    assert not (tmp_path / 'missing').exists()


@pytest.mark.parametrize(
    'values',
    ({'artifact_path': ''}, {'max_artifact_bytes': 0}, {'max_artifact_bytes': 1_073_741_825}),
)
def test_command_request_rejects_invalid_artifact_settings(values: dict[str, str | int]) -> None:
    with pytest.raises(ValidationError):
        WorkspaceCommandRequest.model_validate({'command': 'true', **values})

    assert WorkspaceCommandRequest(command='true').max_artifact_bytes == 67_108_864


async def _execute(
    root: Path,
    *,
    command: str = f'{shlex.quote(sys.executable)} -c {shlex.quote(_SCRIPT)}',
    artifact_path: str | None = None,
    max_artifact_bytes: int = 67_108_864,
) -> WorkspaceCommandResult:
    session = NativeWorkspaceSession(root=root, enabled_operations=frozenset((WorkspaceOperation.COMMAND,)))
    try:
        return await session.command.execute(
            WorkspaceCommandRequest(
                command=command,
                max_output_bytes=24_576,
                max_head_bytes=8_192,
                artifact_path=artifact_path,
                max_artifact_bytes=max_artifact_bytes,
            )
        )
    finally:
        await session.close()
