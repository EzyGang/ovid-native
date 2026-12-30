from functools import partial

from ovid_core.models import BaseModel
from ovid_core.server import (
    CancelArguments,
    CommandRegistration,
    ConversationArguments,
    build_command_handler,
    register_command,
)
from pydantic import Field, NonNegativeInt

from ovid_native.command.models import CommandJobStatus
from ovid_native.shell.jobs import ShellJobs


class ShellJobsWaitArguments(ConversationArguments):
    timeout_seconds: int = Field(ge=0, le=86_400)


class ShellJobItem(BaseModel):
    id: str
    command: str
    pty: bool
    state: CommandJobStatus
    exit_code: int | None
    elapsed_seconds: int


class ShellJobList(BaseModel):
    jobs: tuple[ShellJobItem, ...]


class CancelledShellJobs(BaseModel):
    cancelled: NonNegativeInt


class WaitedShellJobs(BaseModel):
    ended: NonNegativeInt
    running: NonNegativeInt
    queued_reports: NonNegativeInt


def build_shell_job_commands(jobs: ShellJobs | None, *, prefix: str = 'shell-jobs') -> tuple[CommandRegistration, ...]:
    """Build the server commands `<prefix>-list`, `<prefix>-cancel` and `<prefix>-wait`.

    A server without background commands passes `None`, so its client can send the same commands.
    """
    return (
        register_command(
            command_id=f'{prefix}-list',
            description='Background commands of a conversation',
            handler=build_command_handler(ConversationArguments, partial(_list_jobs, jobs)),
            concurrent=True,
        ),
        register_command(
            command_id=f'{prefix}-cancel',
            description='Cancel one background command or every background command of a conversation',
            handler=build_command_handler(CancelArguments[str], partial(_cancel_jobs, jobs)),
            concurrent=True,
        ),
        # The timeout argument bounds the wait, and it can be longer than each limit of the server.
        register_command(
            command_id=f'{prefix}-wait',
            description='Wait until every background command of a conversation has ended or used its wait time',
            handler=build_command_handler(ShellJobsWaitArguments, partial(_wait_for_jobs, jobs)),
            timeout_seconds=None,
            request_timeout=False,
        ),
    )


async def _list_jobs(jobs: ShellJobs | None, arguments: ConversationArguments) -> ShellJobList:
    found = () if jobs is None else jobs.list_jobs(arguments.conversation_id)
    return ShellJobList(
        jobs=tuple(
            ShellJobItem(
                id=job.id,
                command=job.command,
                pty=job.pty,
                state=job.state,
                exit_code=job.exit_code,
                elapsed_seconds=job.get_elapsed_seconds(),
            )
            for job in found
        )
    )


async def _cancel_jobs(jobs: ShellJobs | None, arguments: CancelArguments[str]) -> CancelledShellJobs:
    if jobs is None:
        return CancelledShellJobs(cancelled=0)
    if arguments.id is None:
        return CancelledShellJobs(cancelled=await jobs.cancel_all(arguments.conversation_id))
    found = [job for job in jobs.list_jobs(arguments.conversation_id) if job.id == arguments.id]
    return CancelledShellJobs(cancelled=sum([await jobs.cancel(job) for job in found]))


async def _wait_for_jobs(jobs: ShellJobs | None, arguments: ShellJobsWaitArguments) -> WaitedShellJobs:
    if jobs is None:
        return WaitedShellJobs(ended=0, running=0, queued_reports=0)
    queued = await jobs.wait_for_jobs(arguments.conversation_id, arguments.timeout_seconds)
    known = jobs.list_jobs(arguments.conversation_id)
    ended = sum(job.ended.is_set() for job in known)
    return WaitedShellJobs(ended=ended, running=len(known) - ended, queued_reports=queued)
