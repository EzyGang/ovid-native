from ovid_core.messages import ToolCallPart, ToolReturnPart
from pydantic import ValidationError

from ovid_native.shell.models import ShellArguments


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
