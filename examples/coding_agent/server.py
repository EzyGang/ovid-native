from pathlib import Path

from ovid_core.agents import AgentFactory
from ovid_core.child_runs import BackgroundChildRuns
from ovid_core.config import OvidConfig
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
from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.hook import SnapshotHook
from ovid_native.workspace.service import NativeWorkspaceSession


async def serve(root: Path, *, state: Path, config: OvidConfig, model_factory: ModelFactory | None = None) -> None:
    """Serve the agent for the project in `root` on stdin and stdout. `state` keeps what must survive a restart."""
    store = SqliteStore(state / 'conversations.db')
    snapshots = GitSnapshotStore(state / 'snapshots', excluded_folders=(state,))
    undo_hook = SnapshotHook[None](store=snapshots, root=root, record=store.record_snapshot)
    store.run_ended = undo_hook.finish_run
    undo = UndoCommand(root=root, store=store, snapshots=snapshots)
    events = ServerEventHub()
    background = BackgroundChildRuns(
        history_store=store, store_for=lambda _: store, events=events, shutdown_grace_seconds=5
    )

    workspace = NativeWorkspaceSession(root=root)
    try:
        agent = await build_agent(
            AgentFactory(config=config, model_factory=model_factory),
            root=root,
            workspace=workspace,
            store=store,
            background=background,
            undo_hook=undo_hook,
        )
        undo_command = register_command(
            command_id='undo',
            description='Undo the last file changes',
            handler=build_command_handler(ConversationArguments, undo.undo_last_run),
        )
        server = create_stdio_server(
            agents=(AgentRegistration(id='coding', description='Coding agent', agent=agent),),
            commands=(undo_command,),
            authorize=allow_parent_process,
            store=store,
            events=events,
            report_sources=(background,),
        )
        await server.run()
    finally:
        await background.aclose()
        await workspace.close()
