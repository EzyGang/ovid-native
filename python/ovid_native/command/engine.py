import asyncio
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path

from ovid_native import _native
from ovid_native.command.errors import (
    _ERROR_TRANSLATOR,
    CommandCancelledError,
    CommandClosedError,
    CommandConfigurationError,
    CommandError,
)
from ovid_native.command.models import (
    CommandJobSignal,
    ReapedProcess,
    WorkspaceCommandJobRequest,
    WorkspaceCommandJobSnapshot,
    WorkspaceCommandRequest,
    WorkspaceCommandResult,
    WorkspaceReapReport,
)
from ovid_native.execution import run_native, run_native_translated
from ovid_native.workspace.events import NativeWorkspaceChangeEvents


class CommandEngine:
    def __init__(
        self,
        workspace: _native.NativeWorkspace,
        *,
        root: Path,
        change_events: NativeWorkspaceChangeEvents,
    ) -> None:
        self._workspace = workspace
        self._root = root
        self._change_events = change_events
        self._jobs = _native.NativeCommandJobs(workspace)
        self._job_paths: dict[int, str] = {}
        self._condition = asyncio.Condition()
        self._active: dict[int, _native.NativeCommandCancellation] = {}
        self._next_execution = 0
        self._closed = False

    async def execute(self, request: WorkspaceCommandRequest) -> WorkspaceCommandResult:
        cancellation = _native.NativeCommandCancellation()
        async with self._condition:
            if self._closed:
                raise CommandClosedError('Workspace session is closed')
            execution = self._next_execution
            self._next_execution += 1
            self._active[execution] = cancellation
        try:
            result = await self._run(request, cancellation)
        finally:
            async with self._condition:
                del self._active[execution]
                self._condition.notify_all()
        (
            head,
            tail,
            omitted_bytes,
            exit_code,
            timed_out,
            wall_time_ms,
            revision,
            artifact_bytes,
            dropped_bytes,
            artifact_error,
            output_open,
        ) = result
        return WorkspaceCommandResult(
            head=head,
            tail=tail,
            omitted_bytes=omitted_bytes,
            exit_code=exit_code,
            timed_out=timed_out,
            wall_time_ms=wall_time_ms,
            workspace_revision=revision,
            artifact_bytes=artifact_bytes,
            artifact_dropped_bytes=dropped_bytes,
            artifact_error=artifact_error,
            output_open=output_open,
        )

    async def start(self, request: WorkspaceCommandJobRequest) -> WorkspaceCommandJobSnapshot:
        native_request = _native.NativeCommandJobRequest(
            request.command,
            request.cwd,
            list(request.env.items()),
            request.env_remove,
            request.timeout_seconds,
            (request.cols, request.rows) if request.pty else None,
            request.max_buffer_bytes,
            request.owner_tag,
        )
        started: list[int] = []

        def start_job() -> _native.NativeCommandJobSnapshot:
            values = self._jobs.start(native_request)
            started.append(values[0])
            return values

        try:
            values = await self._run_job_operation(start_job)
        except asyncio.CancelledError:
            # The start runs to its end, and no caller gets the ID that can stop the job.
            await self._discard_jobs(started, request.cwd)
            raise
        self._job_paths[values[0]] = self._resolve_command_path(request.cwd)
        return self._convert_snapshot(values)

    async def poll(self, job_id: int, *, offset: int = 0, strip_ansi: bool = False) -> WorkspaceCommandJobSnapshot:
        _require_range('offset', offset, 0, _MAX_OFFSET)
        return self._convert_snapshot(
            await self._run_job_operation(lambda: self._jobs.poll(job_id, offset, strip_ansi))
        )

    async def write(self, job_id: int, data: str) -> None:
        await self._run_job_operation(lambda: self._jobs.write(job_id, data))

    async def resize(self, job_id: int, *, cols: int, rows: int) -> None:
        _require_range('cols', cols, 1, 1_000)
        _require_range('rows', rows, 1, 1_000)
        await self._run_job_operation(lambda: self._jobs.resize(job_id, cols, rows))

    async def signal(self, job_id: int, signal: CommandJobSignal) -> None:
        await self._run_job_operation(lambda: self._jobs.signal(job_id, signal))

    async def wait(
        self,
        job_id: int,
        *,
        timeout_seconds: float,
        offset: int = 0,
        strip_ansi: bool = False,
    ) -> WorkspaceCommandJobSnapshot:
        _require_range('timeout_seconds', timeout_seconds, 0, 3_600)
        _require_range('offset', offset, 0, _MAX_OFFSET)
        cancellation = _native.NativeCommandCancellation()
        values = await run_native_translated(
            lambda: self._jobs.wait(job_id, offset, strip_ansi, timeout_seconds, cancellation),
            cancellation=cancellation,
            translator=_ERROR_TRANSLATOR,
        )
        return self._convert_snapshot(values)

    async def list(self) -> tuple[WorkspaceCommandJobSnapshot, ...]:
        return tuple(self._convert_snapshot(values) for values in await self._run_job_operation(self._jobs.list_jobs))

    async def close(self) -> None:
        async with self._condition:
            self._closed = True
            for cancellation in self._active.values():
                cancellation.cancel()
            await self._condition.wait_for(lambda: not self._active)
        await run_native(self._jobs.close)

    async def reap_orphans(self) -> WorkspaceReapReport:
        return await reap_orphans(self._workspace)

    async def _discard_jobs(self, job_ids: Sequence[int], cwd: str | None) -> None:
        for job_id in job_ids:
            # A closed session has stopped the job already.
            with suppress(CommandError):
                await self.signal(job_id, 'kill')
            self._invalidate(self._resolve_command_path(cwd), _native.get_workspace_revision(self._workspace))

    async def _run_job_operation[Result](self, operation: Callable[[], Result]) -> Result:
        return await run_native_translated(operation, translator=_ERROR_TRANSLATOR)

    async def _run(
        self,
        request: WorkspaceCommandRequest,
        cancellation: _native.NativeCommandCancellation,
    ) -> _native.NativeCommandResult:
        native_request = _native.NativeCommandRequest(
            request.command,
            request.cwd,
            list(request.env.items()),
            request.env_remove,
            request.timeout_seconds,
            request.max_output_bytes,
            request.max_head_bytes,
            cancellation,
            request.owner_tag,
            request.artifact_path,
            request.max_artifact_bytes,
        )
        try:
            result = await run_native_translated(
                lambda: _native.execute_command(self._workspace, native_request),
                cancellation=cancellation,
                translator=_ERROR_TRANSLATOR,
            )
        except CommandCancelledError, asyncio.CancelledError:
            self._invalidate(self._resolve_command_path(request.cwd), _native.get_workspace_revision(self._workspace))
            raise
        self._invalidate(self._resolve_command_path(request.cwd), result[6])
        return result

    def _convert_snapshot(self, values: _native.NativeCommandJobSnapshot) -> WorkspaceCommandJobSnapshot:
        if values[1] != 'running' and (path := self._job_paths.pop(values[0], None)) is not None:
            self._invalidate(path, _native.get_workspace_revision(self._workspace))
        return WorkspaceCommandJobSnapshot(
            job_id=values[0],
            status=values[1],
            exit_code=values[2],
            head=values[3],
            tail=values[4],
            omitted_bytes=values[5],
            next_offset=values[6],
            truncated_before=values[7],
            wall_time_ms=values[8],
        )

    def _resolve_command_path(self, cwd: str | None) -> str:
        resolved = (self._root / (cwd or '.')).resolve()
        return resolved.relative_to(self._root).as_posix() if resolved.is_relative_to(self._root) else '.'

    def _invalidate(self, path: str, revision: int) -> None:
        self._change_events.publish(
            path=path,
            operation='invalidate',
            destination=None,
            generation=1,
            revision=revision,
        )


_MAX_OFFSET = 2**64 - 1


async def reap_orphans(workspace: _native.NativeWorkspace) -> WorkspaceReapReport:
    """Stop the recorded processes of every dead host in the state directory of `workspace`.

    Reaping is explicit. An application that wants processes to outlive a crashed host does not call it.
    """
    stopped, skipped_live_owners = await run_native_translated(
        lambda: _native.reap_command_orphans(workspace),
        translator=_ERROR_TRANSLATOR,
    )
    return WorkspaceReapReport(
        stopped=tuple(
            ReapedProcess(pid=pid, owner_tag=owner_tag, command_hash_prefix=prefix)
            for pid, owner_tag, prefix in stopped
        ),
        skipped_live_owners=skipped_live_owners,
    )


def _require_range(name: str, value: float, low: float, high: float) -> None:
    if not low <= value <= high:
        raise CommandConfigurationError(f'{name} must be between {low} and {high}')
