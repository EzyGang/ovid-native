from pathlib import Path

from ovid_core.agents import AgentFactory
from ovid_core.child_runs import BackgroundChildRuns
from ovid_core.config import OvidConfig
from ovid_core.permissions import ApprovalMode
from ovid_core.routing import ModelFactory
from ovid_core.server import (
    AgentRegistration,
    ConversationArguments,
    ServerEventHub,
    allow_parent_process,
    build_command_handler,
    create_stdio_server,
    register_command,
)

from coding_agent.agent import build_agent
from coding_agent.store import SqliteStore
from coding_agent.undo import UndoCommand
from ovid_native.shell.job_commands import build_shell_job_commands
from ovid_native.shell.jobs import ShellJobs
from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.hook import SnapshotHook
from ovid_native.workspace.service import NativeWorkspaceSession


async def serve(
    root: Path,
    *,
    state: Path,
    config: OvidConfig,
    mode: ApprovalMode = 'ask',
    model_factory: ModelFactory | None = None,
) -> None:
    """Serve the agent for the project in `root` on stdin and stdout. `state` keeps what must survive a restart."""
    store = SqliteStore(state / 'conversations.db')
    snapshots = GitSnapshotStore(state / 'snapshots', excluded_folders=(state,))
    undo_hook = SnapshotHook[None](store=snapshots, root=root, record=store.record_snapshot)
    undo = UndoCommand(root=root, store=store, snapshots=snapshots, hook=undo_hook)
    events = ServerEventHub()
    background = BackgroundChildRuns(history_store=store, events=events, shutdown_grace_seconds=5)

    workspace = NativeWorkspaceSession(root=root)
    jobs = ShellJobs(workspace=workspace, publish=events.publish)
    try:
        agent = await build_agent(
            AgentFactory(config=config, model_factory=model_factory),
            root=root,
            workspace=workspace,
            background=background,
            jobs=jobs,
            undo_hook=undo_hook,
            mode=mode,
        )
        undo_command = register_command(
            command_id='undo',
            description='Undo the last file changes',
            handler=build_command_handler(ConversationArguments, undo.undo_last_run),
        )
        server = create_stdio_server(
            agents=(
                AgentRegistration(id='coding', description='Coding agent', agent=agent, session_hooks=(undo_hook,)),
            ),
            commands=(undo_command, *build_shell_job_commands(jobs)),
            authorize=allow_parent_process,
            store=store,
            events=events,
            report_sources=(background, jobs),
        )
        await server.run()
    finally:
        await background.aclose()
        await jobs.aclose()
        await workspace.close()
