import asyncio
import logging
from collections.abc import Callable, Generator
from contextlib import contextmanager
from time import monotonic
from typing import Self

from ovid_core.artifacts import ArtifactStore
from ovid_core.errors import ToolRetryError
from ovid_core.redaction import StreamRedactor
from ovid_core.reports import ReportSink
from ovid_core.runtime import ConversationId
from ovid_core.runtime.events import CapabilityEvent
from ovid_core.tools.base import ToolExecutionContext
from pydantic import JsonValue

from ovid_native.command.errors import CommandError
from ovid_native.command.models import WorkspaceCommandJobRequest, WorkspaceCommandJobSnapshot
from ovid_native.shell.errors import ShellJobError
from ovid_native.shell.job import ShellJob, format_output, format_report
from ovid_native.shell.models import ShellJobNames
from ovid_native.workspace.models import WorkspaceSession


logger = logging.getLogger(__name__)


class ShellJobs:
    """The background commands of all conversations. Create one service for the life of the server.

    The close of `workspace` kills its commands, so an application that builds its agents again gives the service a
    session of its own. `artifacts` saves the full output of each ended command, and a report shows the last
    `report_chars` of it. `publish` gets the events of the commands, for example `ServerEventHub.publish`.
    The end of an `async with` block closes the service, and it must come before the close of `workspace`.
    """

    def __init__(
        self,
        *,
        workspace: WorkspaceSession,
        artifacts: ArtifactStore | None = None,
        publish: Callable[[CapabilityEvent], None] | None = None,
        names: ShellJobNames = ShellJobNames(),
        max_jobs: int = 4,
        max_ended_jobs: int = 64,
        report_chars: int = 2_000,
    ) -> None:
        self.workspace = workspace
        self.names = names
        self._provider = workspace.command_jobs
        self._artifacts = artifacts
        self._publish_event = publish
        self._max_jobs = max_jobs
        self._max_ended_jobs = max_ended_jobs
        self._report_chars = report_chars
        self._jobs: dict[str, ShellJob] = {}
        self._report: ReportSink | None = None
        self._queued: dict[ConversationId, int] = {}
        self._watcher: asyncio.Task[None] | None = None
        # Parallel tool calls start commands at the same time, and each start counts for the limit.
        self._start_lock = asyncio.Lock()
        self._is_closed = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    def bind_report(self, report: ReportSink) -> None:
        self._report = report

    def list_jobs(self, conversation_id: ConversationId) -> tuple[ShellJob, ...]:
        return tuple(job for job in self._jobs.values() if job.conversation_id == conversation_id)

    def find_job(self, conversation_id: ConversationId, job_id: str) -> ShellJob:
        job = self._jobs.get(job_id)
        if job is None or job.conversation_id != conversation_id:
            known = ', '.join(item.id for item in self.list_jobs(conversation_id)) or 'none'
            raise ToolRetryError(
                f'Unknown background command {job_id}. The background commands of this conversation: {known}.'
            )
        return job

    async def start[Deps](
        self, context: ToolExecutionContext[Deps], request: WorkspaceCommandJobRequest, *, wait_seconds: int
    ) -> ShellJob:
        """`wait_seconds` is the time that `wait_for_jobs` waits for this command."""
        conversation_id = context.run.conversation_id
        async with self._start_lock:
            self._check_start(conversation_id)
            with _raise_tool_errors():
                snapshot = await self._provider.start(request)
            job = ShellJob.from_request(context, request, native_id=snapshot.job_id, wait_seconds=wait_seconds)
            self._jobs[job.id] = job
            self._publish(job, 'started', {'job_id': job.id, 'command': job.command, 'pty': job.pty})
            if self._watcher is None or self._watcher.done():
                self._watcher = asyncio.create_task(self._watch())
        return job

    async def read_output(
        self, job: ShellJob, *, wait_seconds: float = 0, strip_ansi: bool = True
    ) -> tuple[WorkspaceCommandJobSnapshot, str]:
        """Return the state of the command and its new output without secrets."""
        await job.wait_for_end(wait_seconds)
        with _raise_tool_errors():
            snapshot = await self._provider.poll(job.native_id, offset=job.offset, strip_ansi=strip_ansi)
        job.offset = snapshot.next_offset
        return snapshot, format_output(snapshot, job.redactor, job.unread)

    async def cancel(self, job: ShellJob) -> bool:
        """Return whether the cancel stopped the command. A command that ended before the signal keeps its result."""
        if job.state != 'running':
            return False

        for signal in ('terminate', 'kill'):
            with _raise_tool_errors():
                await self._provider.signal(job.native_id, signal)
            await job.wait_for_end(5)
            if job.state != 'running':
                return job.state == 'killed'
        raise ShellJobError(f'Background command {job.id} is still running after two stop signals.')

    async def cancel_all(self, conversation_id: ConversationId) -> int:
        return sum(await asyncio.gather(*(self.cancel(job) for job in self.list_jobs(conversation_id))))

    async def wait_for_jobs(self, conversation_id: ConversationId, timeout_seconds: float) -> int:
        """Wait for each command at most its own `wait_seconds`, and never longer than `timeout_seconds`.

        Return the number of reports that the sink queued for the conversation since the previous wait.
        """
        jobs = self.list_jobs(conversation_id)
        await asyncio.gather(*(job.wait_for_end(min(job.wait_seconds, timeout_seconds)) for job in jobs))
        return self._queued.pop(conversation_id, 0)

    async def aclose(self) -> None:
        """Stop each command without a report, and refuse new ones. Close the workspace session after this call."""
        async with self._start_lock:
            self._is_closed = True
        if self._watcher is not None:
            self._watcher.cancel()
            await asyncio.wait((self._watcher,))

        jobs = self._jobs.values()
        # An ended command can leave processes, which the signal also stops. The close of the session repeats the stop.
        await asyncio.gather(*(self._provider.signal(job.native_id, 'kill') for job in jobs), return_exceptions=True)
        for job in jobs:
            if job.state == 'running':
                job.state, job.ended_at = 'killed', monotonic()
            job.ended.set()

    def _check_start(self, conversation_id: ConversationId) -> None:
        if self._is_closed:
            raise ShellJobError('The server ends, so no new background command can start.')
        running = sum(job.state == 'running' for job in self.list_jobs(conversation_id))
        if running >= self._max_jobs:
            raise ShellJobError(
                f'This conversation has {running} running background commands, the {self.names.limit} limit. '
                f'Cancel one with {self.names.cancel}, or wait for one to end.'
            )

    async def _watch(self) -> None:
        # One `list` call a second serves every job, where a native `wait` would hold one executor thread for each job.
        while any(job.state == 'running' for job in self._jobs.values()):
            await asyncio.sleep(1)
            ended = {item.job_id: item for item in await self._provider.list() if item.status != 'running'}
            jobs = [job for job in self._jobs.values() if job.state == 'running' and job.native_id in ended]
            results = await asyncio.gather(
                *(self._finish(job, ended[job.native_id]) for job in jobs), return_exceptions=True
            )
            for job, error in zip(jobs, results, strict=True):
                if error is not None:
                    logger.warning('Background command %s ended without a report', job.id, exc_info=error)
            self._forget_oldest_jobs()

    def _forget_oldest_jobs(self) -> None:
        ended = [job.id for job in self._jobs.values() if job.state != 'running']
        for job_id in ended[: max(len(ended) - self._max_ended_jobs, 0)]:
            del self._jobs[job_id]

    async def _finish(self, job: ShellJob, ended: WorkspaceCommandJobSnapshot) -> None:
        job.state, job.exit_code, job.ended_at = ended.status, ended.exit_code, monotonic()
        try:
            self._publish(
                job,
                'finished',
                {
                    'job_id': job.id,
                    'command': job.command,
                    'state': job.state,
                    'exit_code': job.exit_code,
                    'duration_ms': ended.wall_time_ms,
                },
            )
            snapshot = await self._provider.poll(job.native_id)
            output = format_output(snapshot, job.redactor, StreamRedactor(job.redactor))
            await self._save_output(job, output)
            tail = output[max(len(output) - self._report_chars, 0) :]
            await self._send_report(job, format_report(job, tail, duration_ms=ended.wall_time_ms))
        finally:
            job.ended.set()

    async def _save_output(self, job: ShellJob, output: str) -> None:
        if self._artifacts is None or not output:
            return

        try:
            job.artifact = (await self._artifacts.write_artifact(job.conversation_id, output)).address
        except OSError as error:
            job.artifact_error = str(error)

    async def _send_report(self, job: ShellJob, text: str) -> None:
        if self._report is None or await self._report(job.conversation_id, text) != 'queued':
            return

        self._queued[job.conversation_id] = self._queued.get(job.conversation_id, 0) + 1
        if job.state != 'killed':
            self._publish(job, 'report_queued', {'job_id': job.id})

    def _publish(self, job: ShellJob, event: str, payload: dict[str, JsonValue]) -> None:
        if self._publish_event is None:
            return

        self._publish_event(
            CapabilityEvent(
                run_id=job.run_id,
                conversation_id=job.conversation_id,
                sequence=job.sequence,
                capability_id=self.names.capability,
                event=f'{self.names.event}.{event}',
                payload=payload,
                tool_call_id=job.tool_call_id,
                tool_name=self.names.start,
            )
        )
        job.sequence += 1


@contextmanager
def _raise_tool_errors() -> Generator[None]:
    try:
        yield
    except CommandError as error:
        raise ShellJobError(str(error)) from error
