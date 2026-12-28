from collections.abc import Mapping

from ovid_core.messages import ToolCallPart, ToolReturnPart
from pydantic import JsonValue, ValidationError

from ovid_native.command.models import CommandReading
from ovid_native.command.reading import read_command
from ovid_native.shell.models import ShellArguments


def read_shell_call(arguments: Mapping[str, JsonValue]) -> CommandReading | None:
    """Read the command in the arguments of a call that runs or starts one, for a hook or an approval.

    `None` means that the call has no command text. The tools refuse such a call.
    The call blocks its thread, so an async caller runs it in a worker thread.
    """
    command = arguments.get('command')
    if not isinstance(command, str):
        return None

    # The tool also accepts a text such as "true" for `pty`.
    reading = read_command(command, platform_shell=arguments.get('pty', False) is not False)
    # A variable such as `PATH` can change what each program does.
    return reading.model_copy(update={'certain': ()}) if arguments.get('env') else reading


def format_shell_stub(call: ToolCallPart, result: ToolReturnPart) -> str | None:
    """Describe a foreground call in one line, for a context pruning that removes its output."""
    try:
        arguments = (
            ShellArguments.model_validate_json(call.arguments)
            if isinstance(call.arguments, str)
            else ShellArguments.model_validate(call.arguments)
        )
    except ValidationError:
        return None
    if not isinstance(result.metadata, dict) or not isinstance(result.content, str):
        return None

    status = 'timed out' if result.metadata.get('timed_out') else f'exit code {result.metadata.get("exit_code")}'
    command = ' '.join(arguments.command.split())
    shown = command if len(command) <= 200 else f'{command[:200]}…'
    return f'{call.tool_name} `{shown}`, {status}, {len(result.content.splitlines())} lines'
