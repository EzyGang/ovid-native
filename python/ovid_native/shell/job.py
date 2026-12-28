import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from time import monotonic
from typing import Any, Self

from ovid_core.redaction import SecretRedactor, StreamRedactor
from ovid_core.runtime import ConversationId, RunId
from ovid_core.tools.base import ToolExecutionContext

from ovid_native.command.models import CommandJobStatus, WorkspaceCommandJobRequest, WorkspaceCommandJobSnapshot


@dataclass(slots=True, kw_only=True)
class ShellJob:
    id: str
    native_id: int
    conversation_id: ConversationId
    run_id: RunId
    tool_call_id: str
    command: str
    pty: bool
    wait_seconds: int
    redactor: SecretRedactor
    # Two reads can split a secret, so the stream keeps the end of the last read when it can start one.
    unread: StreamRedactor
    state: CommandJobStatus = 'running'
    exit_code: int | None = None
    started_at: float = field(default_factory=monotonic)
    ended_at: float | None = None
    offset: int = 0
    artifact: str | None = None
    artifact_error: str | None = None
    sequence: int = 0
    ended: asyncio.Event = field(default_factory=asyncio.Event)

    @classmethod
    def from_request(
        cls,
        context: ToolExecutionContext[Any],
        request: WorkspaceCommandJobRequest,
        *,
        native_id: int,
        wait_seconds: int,
    ) -> Self:
        conversation_id, redactor = context.run.conversation_id, context.redactor
        return cls(
            id=f'{str(conversation_id)[:8]}-{native_id}',
            native_id=native_id,
            conversation_id=conversation_id,
            run_id=context.run.run_id,
            tool_call_id=context.tool_call_id,
            # A cut before the redaction could leave a part of a secret.
            command=redactor.redact(request.command).strip().partition('\n')[0][:200],
            pty=request.pty,
            wait_seconds=wait_seconds,
            redactor=redactor,
            unread=StreamRedactor(redactor),
        )

    def get_elapsed_seconds(self) -> int:
        return int((self.ended_at or monotonic()) - self.started_at)

    async def wait_for_end(self, timeout_seconds: float) -> None:
        """Return when the command has ended or the time is over."""
        with suppress(TimeoutError):
            async with asyncio.timeout(timeout_seconds):
                await self.ended.wait()


def format_output(snapshot: WorkspaceCommandJobSnapshot, redactor: SecretRedactor, stream: StreamRedactor) -> str:
    """Return the output without secrets. A running command can hold back the end of its output in the `stream`."""
    if snapshot.omitted_bytes:
        head = redactor.redact_cut(stream.feed(snapshot.head) + stream.flush(), end=True)
        tail = stream.feed(redactor.redact_cut(snapshot.tail, start=True))
        output = f'{head}\n[… {snapshot.omitted_bytes} bytes omitted …]\n{tail}'
    else:
        output = stream.feed(snapshot.head + snapshot.tail)
    return output if snapshot.status == 'running' else output + stream.flush()


def describe_state(state: CommandJobStatus, exit_code: int | None) -> str:
    return state if exit_code is None else f'{state}, exit code {exit_code}'


def describe_saved_output(job: ShellJob) -> str:
    if job.artifact_error is not None:
        return f'The full output could not be saved: {job.artifact_error}.'
    return f'The full output is saved as {job.artifact}.' if job.artifact else ''


def format_report(job: ShellJob, output: str, *, duration_ms: int) -> str:
    if job.state == 'killed':
        return f'Background command {job.id} was cancelled.'

    ending = f'ended: {describe_state(job.state, job.exit_code)}, after {duration_ms / 1_000:.1f} s.'
    saved = f'\n\n{text}' if (text := describe_saved_output(job)) else ''
    return f'Background command {job.id} (`{job.command}`) {ending}\n\n{output or "(no output)"}{saved}'
