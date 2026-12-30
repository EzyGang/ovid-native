import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal

from ovid_core.errors import ToolExecutionError
from ovid_core.hooks import BaseToolHook, ToolCall
from ovid_core.runtime import ConversationId, RunId
from ovid_core.sessions import BaseSessionHook, RunEnd, SessionContext
from ovid_core.tools import ToolExecutionContext

from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.models import RunSnapshot, SnapshotStore


def can_change_files(call: ToolCall) -> bool:
    """Tell whether a tool call can change files of the workspace.

    A call can change files when its effect is not `read` and is unsafe to replay. An MCP call always can, because its
    server can give a wrong hint. The `run_code` call of the code mode cannot, because a script changes files only
    through tool calls, and each of them reaches the hooks.
    """
    if (call.source, call.tool_name) == ('external', 'run_code'):
        return False

    return call.source == 'mcp' or (call.effect.kind != 'read' and call.effect.replay == 'unsafe')


class SnapshotHook[Deps](BaseToolHook[Deps], BaseSessionHook):
    """Snapshot the workspace before the first tool call of a run that can change files, and once after that run.

    `record` keeps each snapshot for a later undo. Give the hook to the agent definition as a tool hook, and to the
    agent registration as a session hook. Without a server, call `finish_run` after each run, also after a failed or
    cancelled one. Without an available store, runs get no snapshot.

    A run end has no time limit. Without its `after` snapshot, an undo cannot see what the user changed after the run.
    """

    run_end_has_time_limit = False

    def __init__(self, *, store: SnapshotStore, root: Path, record: Callable[[RunSnapshot], Awaitable[None]]) -> None:
        self.store = store
        self.root = root
        self._record = record
        self._snapshot_runs: dict[ConversationId, RunId] = {}
        self._unfinished: set[ConversationId] = set()
        self._lock = asyncio.Lock()

    async def handle_tool_start(self, context: ToolExecutionContext[Deps], call: ToolCall) -> None:
        run = context.run
        if can_change_files(call) and self.store.is_available(self.root):
            async with self._lock:
                if self._snapshot_runs.get(run.conversation_id) != run.run_id:
                    try:
                        await self._take_snapshot(run.conversation_id, run.run_id, 'before')
                    except SnapshotError as error:
                        # The model and the user see the text of this error type in the denial.
                        raise ToolExecutionError(f'The snapshot of the workspace failed. {error}') from error
                    self._snapshot_runs[run.conversation_id] = run.run_id
                    self._unfinished.add(run.conversation_id)

    async def handle_run_end(self, context: SessionContext, end: RunEnd) -> None:
        await self.finish_run(context.conversation_id, end.run_id)

    def has_unfinished_run(self, conversation_id: ConversationId) -> bool:
        """Return `True` from the `before` snapshot of a run until its `after` snapshot is recorded or failed.

        An undo must not read the recorded snapshots in this time.
        """
        return conversation_id in self._unfinished

    async def finish_run(self, conversation_id: ConversationId, run_id: RunId) -> None:
        """Snapshot the workspace again when the run has a `before` snapshot."""
        async with self._lock:
            if self._snapshot_runs.get(conversation_id) == run_id:
                try:
                    await self._take_snapshot(conversation_id, run_id, 'after')
                finally:
                    self._unfinished.discard(conversation_id)

    async def _take_snapshot(
        self, conversation_id: ConversationId, run_id: RunId, stage: Literal['before', 'after']
    ) -> None:
        snapshot_id = await self.store.snapshot(self.root)
        await self._record(
            RunSnapshot(conversation_id=conversation_id, run_id=run_id, stage=stage, snapshot_id=snapshot_id)
        )
