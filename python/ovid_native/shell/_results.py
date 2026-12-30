from functools import partial

from ovid_core.artifacts import Artifact
from ovid_core.redaction import SecretRedactor
from ovid_core.tools.models import ToolResult
from pydantic import JsonValue

from ovid_native.command.models import WorkspaceCommandResult
from ovid_native.execution import run_native
from ovid_native.shell.models import OutputLimit, ShellScriptResult


async def redact_execution(
    execution: WorkspaceCommandResult, artifact: Artifact | None, redactor: SecretRedactor
) -> WorkspaceCommandResult:
    """Redact the parts of a secret at the omission, and the artifact file that native wrote.

    An incomplete artifact file goes away, because the result does not name it.
    """
    update: dict[str, str] = {}
    if execution.omitted_bytes:
        update = {
            'head': redactor.redact_cut(execution.head, end=True),
            'tail': redactor.redact_cut(execution.tail, start=True),
        }
    if artifact is not None and execution.artifact_error is not None:
        artifact.path.unlink(missing_ok=True)
    elif artifact is not None and execution.artifact_bytes:
        try:
            # A cancelled call waits for the end, so the replacement cannot create the file again after its removal.
            await run_native(partial(redactor.redact_file, artifact.path))
        except OSError as error:
            artifact.path.unlink(missing_ok=True)
            update['artifact_error'] = str(error)
    return execution.model_copy(update=update)


def list_notices(execution: WorkspaceCommandResult, address: str | None, *, saved_notice: str) -> tuple[str, ...]:
    notices: list[str] = []
    if execution.output_open:
        notices.append('A background process still holds the output. The result does not contain its later output.')
    if execution.artifact_error is not None:
        notices.append(f'The full output could not be saved: {execution.artifact_error}')
    elif address is not None:
        size = execution.artifact_bytes + execution.artifact_dropped_bytes
        notices.append(f'The full output has {size:,} bytes. {saved_notice.replace("{address}", address)}')
        if execution.artifact_dropped_bytes:
            notices.append(
                f'The artifact size limit dropped the last {execution.artifact_dropped_bytes:,} bytes. '
                f'The artifact keeps the first {execution.artifact_bytes:,} bytes.'
            )
    return tuple(notices)


def build_script_result(execution: WorkspaceCommandResult, address: str | None, notices: tuple[str, ...]) -> ToolResult:
    output, omitted_bytes = _merge_output(execution)
    result = ShellScriptResult(
        exit_code=execution.exit_code,
        timed_out=execution.timed_out,
        output=output,
        omitted_bytes=omitted_bytes,
        artifact=address,
        notices=notices,
    )
    return ToolResult(content=result.model_dump(mode='json'))


def build_model_result(
    execution: WorkspaceCommandResult, address: str | None, notices: tuple[str, ...], *, timeout_seconds: int
) -> ToolResult:
    output, omitted_bytes = _merge_output(execution)
    ending = (
        f'Command timed out after {timeout_seconds} seconds.'
        if execution.timed_out
        else f'Command exited with code {execution.exit_code}.'
    )
    metadata: dict[str, JsonValue] = {
        'exit_code': execution.exit_code,
        'timed_out': execution.timed_out,
        'omitted_bytes': omitted_bytes,
        'wall_time_ms': execution.wall_time_ms,
    }
    if address is not None:
        metadata['artifact'] = address
    return ToolResult(content='\n'.join((output.rstrip('\r\n') or '(no output)', ending, *notices)), metadata=metadata)


def describe_limit(limit: OutputLimit) -> str:
    size, head, tail = map(_format_size, (limit.max_bytes, limit.head_bytes, limit.tail_bytes))
    return f'Output over {size} keeps the first {head} and the last {tail}'


def cut_output(output: str, limit: OutputLimit) -> str:
    data = output.encode()
    if len(data) <= limit.max_bytes:
        return output

    head = data[: limit.head_bytes].decode(errors='ignore')
    tail = data[-limit.tail_bytes :].decode(errors='ignore')
    omitted = len(data) - len(head.encode()) - len(tail.encode())
    return f'{head}\n[… {omitted} bytes omitted …]\n{tail}'


def _format_size(size: int) -> str:
    for unit, name in ((1_048_576, 'MiB'), (1_024, 'KiB')):
        if size and size % unit == 0:
            return f'{size // unit} {name}'
    return f'{size} bytes'


def _merge_output(execution: WorkspaceCommandResult) -> tuple[str, int]:
    """Return the output with its omission marker line, and the number of omitted bytes."""
    if not execution.omitted_bytes:
        return execution.head + execution.tail, 0

    # Native cuts the head at a character boundary. Cut it back to its last line end.
    head, newline, cut = execution.head.rpartition('\n')
    omitted_bytes = execution.omitted_bytes + len(cut.encode())
    return f'{head}{newline}[… {omitted_bytes} bytes omitted …]\n{execution.tail}', omitted_bytes
