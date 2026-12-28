# Ovid Native has a command engine, but no shell tool for the model. Delete this file when it has one.
from ovid_core.credentials import MODEL_KEY_VARIABLES
from ovid_core.models import BaseModel
from ovid_core.tools import BaseTool, ToolApproval, ToolExecutionContext, ToolResult
from pydantic import Field

from ovid_native.command.models import WorkspaceCommandRequest
from ovid_native.workspace.models import WorkspaceCommandProvider


class ShellArguments(BaseModel):
    command: str = Field(min_length=1)
    timeout_seconds: int = Field(default=120, ge=1, le=600)


class ShellTool(BaseTool[None, ShellArguments, ToolResult]):
    id = 'shell'
    description = 'Run one command in the project folder and return its output and exit code. It gets no input.'
    args_type = ShellArguments
    result_type = ToolResult
    approval = ToolApproval(required=True, reason='Run a command')
    timeout_seconds = 610

    def __init__(self, commands: WorkspaceCommandProvider) -> None:
        self._commands = commands

    async def execute(self, context: ToolExecutionContext[None], arguments: ShellArguments) -> ToolResult:
        result = await self._commands.execute(
            WorkspaceCommandRequest(
                command=arguments.command,
                timeout_seconds=arguments.timeout_seconds,
                env_remove=tuple(MODEL_KEY_VARIABLES),
            )
        )

        output = result.tail
        if result.omitted_bytes:
            # The agent masks complete secrets. Only this tool knows that the cut can leave a part of one.
            output = f'[{result.omitted_bytes} bytes omitted]\n{context.redactor.redact_cut(output, start=True)}'
        ending = 'timed out' if result.timed_out else f'exit code {result.exit_code}'

        return ToolResult(content=f'{output}\n[{ending}]')
