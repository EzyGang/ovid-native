import asyncio
from pathlib import Path
from typing import Unpack

from ovid_core.artifacts import Artifact, ArtifactStore
from ovid_core.errors import ToolExecutionError
from ovid_core.tools.access import CallAccess
from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolApproval, ToolEffect, ToolResult
from pydantic import Field, create_model

from ovid_native.command.errors import CommandError
from ovid_native.command.models import WorkspaceCommandRequest, WorkspaceCommandResult
from ovid_native.shell._redirected_files import list_changed_files, read_target_stamps
from ovid_native.shell._results import (
    build_model_result,
    build_script_result,
    describe_limit,
    list_notices,
    redact_execution,
)
from ovid_native.shell.access import describe_shell_call
from ovid_native.shell.models import ShellArguments, ShellEnvironment, ShellLimits, ShellScriptResult
from ovid_native.workspace.models import WorkspaceCommandProvider
from ovid_native.workspace.toolsets import ToolText, WorkspaceTool


class ShellTool[Deps](WorkspaceTool[Deps, ShellArguments, ToolResult]):
    id = 'ovid_native.shell.run'
    presentation = ToolPresentation(wire_name='shell')
    result_type = ToolResult
    script_result_type = ShellScriptResult
    effect = ToolEffect(kind='external', replay='unsafe')

    def __init__(
        self,
        *,
        provider: WorkspaceCommandProvider,
        root: Path | None,
        approval: ToolApproval,
        artifacts: ArtifactStore | None,
        environment: ShellEnvironment,
        limits: ShellLimits,
        saved_notice: str,
        **text: Unpack[ToolText],
    ) -> None:
        self._provider = provider
        self._root = root
        self._artifacts = artifacts
        self._environment = environment
        self._script_limit = limits.script_output
        self._model_limit = limits.output if artifacts is None else limits.saved_output
        self._saved_notice = saved_notice
        self.approval = approval
        max_timeout = limits.max_timeout_seconds
        self.timeout_seconds = max_timeout + 5
        timeout = Field(default=min(limits.default_timeout_seconds, max_timeout), ge=1, le=max_timeout)
        self.args_type = create_model('ShellArguments', __base__=ShellArguments, timeout_seconds=(int, timeout))
        self.description = self._build_description()
        super().__init__(**text)

    async def describe_access(self, context: ToolExecutionContext[Deps], arguments: ShellArguments) -> CallAccess:
        del context
        return await describe_shell_call(arguments)

    async def execute(self, context: ToolExecutionContext[Deps], arguments: ShellArguments) -> ToolResult:
        artifact = (
            None if self._artifacts is None else await self._artifacts.create_artifact(context.run.conversation_id)
        )
        try:
            execution, changed = await self._run(self._build_request(context, arguments, artifact))
            execution = await redact_execution(execution, artifact, context.redactor)
        except BaseException:
            # The file can have the output with its secrets, and no result names the file.
            if artifact is not None:
                artifact.path.unlink(missing_ok=True)
            raise

        is_saved = artifact is not None and execution.artifact_error is None and execution.artifact_bytes > 0
        address = artifact.address if artifact is not None and is_saved else None
        notices = list_notices(execution, address, saved_notice=self._saved_notice)
        result = (
            build_script_result(execution, address, notices)
            if context.script_call
            else build_model_result(execution, address, notices, timeout_seconds=arguments.timeout_seconds)
        )
        return (
            result.model_copy(update={'metadata': {**result.metadata, 'changed_paths': changed}}) if changed else result
        )

    def _build_request(
        self, context: ToolExecutionContext[Deps], arguments: ShellArguments, artifact: Artifact | None
    ) -> WorkspaceCommandRequest:
        limit = self._script_limit if context.script_call else self._model_limit
        return WorkspaceCommandRequest(
            command=arguments.command,
            cwd=arguments.cwd,
            env=self._environment.build_variables(arguments.env),
            env_remove=tuple(sorted(self._environment.removed)),
            timeout_seconds=arguments.timeout_seconds,
            max_output_bytes=limit.max_bytes,
            max_head_bytes=limit.head_bytes,
            owner_tag=context.tool_call_id[:128] or None,
            artifact_path=None if artifact is None else str(artifact.path),
        )

    async def _run(self, request: WorkspaceCommandRequest) -> tuple[WorkspaceCommandResult, list[str]]:
        """Return the result, and the files that the redirects of the command changed."""
        root = self._root
        # Without a root, only the provider knows where the command runs.
        stamps = {} if root is None else await asyncio.to_thread(read_target_stamps, request, root)
        try:
            execution = await self._provider.execute(request)
        except CommandError as error:
            raise ToolExecutionError(str(error)) from error
        return execution, [] if root is None else await asyncio.to_thread(list_changed_files, stamps, root)

    def _build_description(self) -> str:
        saved = (
            ''
            if self._artifacts is None
            else ' The full output is then saved as an artifact, and the result names its artifact:// address.'
        )
        keys = (
            ' The API keys of model providers are removed from the command environment, and a command that needs one '
            'gets it through env.'
            if self._environment.removed
            else ''
        )
        return (
            'Run one non-interactive command in the workspace and wait for it to end. Use cwd instead of cd prefixes, '
            'env for environment additions, and timeout_seconds for a deadline. Standard output and standard error '
            f'are merged. {describe_limit(self._model_limit)}, and a marker line gives the number of omitted bytes.'
            f'{saved} Nonzero exits return their output and exit code so they can be diagnosed.{keys}'
        )
