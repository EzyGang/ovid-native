from pathlib import Path

from ovid_core.errors import AgentRunError
from ovid_core.server import ConversationArguments

from coding_agent.store import SqliteStore
from ovid_native.snapshots.hook import SnapshotHook
from ovid_native.snapshots.models import SnapshotStore
from ovid_native.snapshots.undo import UndoPlan, plan_undo


class UndoCommand:
    """Restore the files that the last run with file changes changed. With conflicts, change nothing."""

    def __init__(self, *, root: Path, store: SqliteStore, snapshots: SnapshotStore, hook: SnapshotHook[None]) -> None:
        self._root = root
        self._store = store
        self._snapshots = snapshots
        self._hook = hook

    async def undo_last_run(self, arguments: ConversationArguments) -> UndoPlan:
        if self._hook.has_unfinished_run(arguments.conversation_id):
            raise AgentRunError('The last run did not end yet.')

        recorded = await self._store.load_snapshots(arguments.conversation_id)
        for run_id in reversed(dict.fromkeys(snapshot.run_id for snapshot in recorded)):
            run = [snapshot for snapshot in recorded if snapshot.run_id == run_id]
            plan = await plan_undo(self._snapshots, root=self._root, snapshots=run)
            if plan.snapshot_id is None or plan.conflicts:
                return plan

            await self._snapshots.restore(self._root, plan.snapshot_id, plan.paths)
            await self._store.remove_snapshots(run_id)
            if plan.paths:
                return plan

        return UndoPlan()
