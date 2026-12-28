import asyncio
from time import monotonic
from typing import Unpack

from ovid_core.tools.access import CallAccess
from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolApproval, ToolEffect, ToolResult

from ovid_native.command.models import WorkspaceCommandJobRequest, WorkspaceCommandJobSnapshot
from ovid_native.shell._results import cut_output, describe_limit
from ovid_native.shell.access import describe_shell_call
from ovid_native.shell.job import ShellJob, describe_saved_output, describe_state
from ovid_native.shell.jobs import ShellJobs
from ovid_native.shell.models import (
    OutputLimit,
    ShellCancelArguments,
    ShellEnvironment,
    ShellOutputArguments,
    ShellStartArguments,
    ShellStatusArguments,
)
from ovid_native.workspace.toolsets import ToolText, WorkspaceTool


class ShellStartTool[Deps](WorkspaceTool[Deps, ShellStartArguments, ToolResult]):
    id = 'ovid_native.shell_jobs.start'
    presentation = ToolPresentation(wire_name='shell_start')
    args_type = ShellStartArguments
    result_type = ToolResult
    effect = ToolEffect(kind='external', replay='unsafe')

    def __init__(
        self,
        *,
        jobs: ShellJobs,
        approval: ToolApproval,
        environment: ShellEnvironment,
        limit: OutputLimit,
        max_wait_seconds: int,
        **text: Unpack[ToolText],
    ) -> None:
        self._jobs = jobs
        self._environment = environment
        self._limit = limit
        self.approval = approval
        self.description = (
            'Start one command in the background in the workspace. It returns at once with the job ID, the state and '
            'the first output of the command. Set wait_seconds to the time that a non-interactive session waits for '
            'this command after your last turn. Use 0 for a server or a watch command. The maximum is '
            f'{max_wait_seconds} seconds. Set timeout_seconds for a deadline, or leave it empty for a command that '
            f'runs until {jobs.names.cancel}. Set pty to true for a program that needs a terminal. The shell of the '
            'system then runs the command.'
        )
        super().__init__(**text)

    async def describe_access(self, context: ToolExecutionContext[Deps], arguments: ShellStartArguments) -> CallAccess:
        del context
        return await describe_shell_call(arguments, platform_shell=arguments.pty)

    async def execute(self, context: ToolExecutionContext[Deps], arguments: ShellStartArguments) -> ToolResult:
        job = await self._jobs.start(
            context,
            WorkspaceCommandJobRequest(
                command=arguments.command,
                cwd=arguments.cwd,
                env=self._environment.build_variables(arguments.env, pty=arguments.pty),
                env_remove=tuple(sorted(self._environment.removed)),
                timeout_seconds=arguments.timeout_seconds,
                pty=arguments.pty,
                owner_tag=context.tool_call_id[:128] or None,
            ),
            wait_seconds=arguments.wait_seconds,
        )
        deadline = monotonic() + 2
        snapshot, output = await self._jobs.read_output(job)
        while not output and snapshot.status == 'running' and monotonic() < deadline:
            await asyncio.sleep(0.1)
            snapshot, output = await self._jobs.read_output(job)
        return ToolResult(
            content=f'Started background command {job.id}.\n{_format_result(job, snapshot, output, self._limit)}',
            metadata={'job_id': job.id, 'state': snapshot.status},
        )


class ShellStatusTool[Deps](WorkspaceTool[Deps, ShellStatusArguments, ToolResult]):
    id = 'ovid_native.shell_jobs.status'
    description = (
        'List the background commands of this conversation, or only the commands with the given IDs, with their state, '
        'exit code and elapsed time.'
    )
    presentation = ToolPresentation(wire_name='shell_status')
    args_type = ShellStatusArguments
    result_type = ToolResult
    effect = ToolEffect(kind='read', replay='safe')
    access = CallAccess(complete=True)

    def __init__(self, *, jobs: ShellJobs, **text: Unpack[ToolText]) -> None:
        super().__init__(**text)
        self._jobs = jobs

    async def execute(self, context: ToolExecutionContext[Deps], arguments: ShellStatusArguments) -> ToolResult:
        conversation_id = context.run.conversation_id
        jobs = (
            self._jobs.list_jobs(conversation_id)
            if arguments.ids is None
            else tuple(self._jobs.find_job(conversation_id, job_id) for job_id in arguments.ids)
        )
        lines = (
            f'{job.id}: {describe_state(job.state, job.exit_code)}, {job.get_elapsed_seconds()} s, `{job.command}`'
            for job in jobs
        )
        return ToolResult(content='\n'.join(lines) or 'This conversation has no background commands.')


class ShellOutputTool[Deps](WorkspaceTool[Deps, ShellOutputArguments, ToolResult]):
    id = 'ovid_native.shell_jobs.output'
    presentation = ToolPresentation(wire_name='shell_output')
    args_type = ShellOutputArguments
    result_type = ToolResult
    effect = ToolEffect(kind='read', replay='safe')
    access = CallAccess(complete=True)

    def __init__(self, *, jobs: ShellJobs, limit: OutputLimit, max_wait_seconds: int, **text: Unpack[ToolText]) -> None:
        self._jobs = jobs
        self._limit = limit
        self._max_wait_seconds = max_wait_seconds
        self.timeout_seconds = max_wait_seconds + 10
        self.description = (
            'Return the output of a background command since the last read, and its state. Set wait_seconds to wait '
            f'up to that time for the command to end. The maximum is {max_wait_seconds} seconds. '
            f'{describe_limit(limit)}.'
        )
        super().__init__(**text)

    async def execute(self, context: ToolExecutionContext[Deps], arguments: ShellOutputArguments) -> ToolResult:
        job = self._jobs.find_job(context.run.conversation_id, arguments.id)
        snapshot, output = await self._jobs.read_output(
            job,
            wait_seconds=min(arguments.wait_seconds, self._max_wait_seconds),
            strip_ansi=arguments.strip_ansi,
        )
        return ToolResult(
            content=_format_result(job, snapshot, output, self._limit),
            metadata={'job_id': job.id, 'state': snapshot.status},
        )


class ShellCancelTool[Deps](WorkspaceTool[Deps, ShellCancelArguments, ToolResult]):
    id = 'ovid_native.shell_jobs.cancel'
    description = 'Stop a background command and every process that it started.'
    presentation = ToolPresentation(wire_name='shell_cancel')
    args_type = ShellCancelArguments
    result_type = ToolResult
    effect = ToolEffect(kind='external', replay='safe')
    # The user approved the command when it started, and the end of it reaches nothing new.
    access = CallAccess(complete=True)

    def __init__(self, *, jobs: ShellJobs, **text: Unpack[ToolText]) -> None:
        super().__init__(**text)
        self._jobs = jobs

    async def execute(self, context: ToolExecutionContext[Deps], arguments: ShellCancelArguments) -> ToolResult:
        job = self._jobs.find_job(context.run.conversation_id, arguments.id)
        action = 'was stopped' if await self._jobs.cancel(job) else 'had already ended'
        return ToolResult(
            content=f'Background command {job.id} {action}: {describe_state(job.state, job.exit_code)}.',
            metadata={'job_id': job.id, 'state': job.state},
        )


def _format_result(job: ShellJob, snapshot: WorkspaceCommandJobSnapshot, output: str, limit: OutputLimit) -> str:
    output = cut_output(output.rstrip('\r\n'), limit)
    status, exit_code = snapshot.status, snapshot.exit_code
    state = 'is running' if status == 'running' else f'ended: {describe_state(status, exit_code)}'
    saved = f'\n{text}' if (text := describe_saved_output(job)) else ''
    return f'{output or "(no new output)"}\nBackground command {job.id} {state}.{saved}'
