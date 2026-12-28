from pathlib import Path

from ovid_core.server import ConversationArguments

from coding_agent.store import SqliteStore
from ovid_native.snapshots.models import SnapshotStore
from ovid_native.snapshots.undo import UndoPlan, plan_undo


class UndoCommand:
    """Restore the files that the last run with file changes changed. With conflicts, change nothing."""

    def __init__(self, *, root: Path, store: SqliteStore, snapshots: SnapshotStore) -> None:
        self._root = root
        self._store = store
        self._snapshots = snapshots

    async def undo_last_run(self, arguments: ConversationArguments) -> UndoPlan:
        recorded = await self._store.load_snapshots(arguments.conversation_id)
        for run_id in reversed(dict.fromkeys(snapshot.run_id for snapshot in recorded)):
            stages = {snapshot.stage: snapshot.snapshot_id for snapshot in recorded if snapshot.run_id == run_id}
            before = stages['before']
            plan = await plan_undo(self._snapshots, root=self._root, runs=((before, stages.get('after')),))
            if plan.conflicts:
                return plan

            await self._snapshots.restore(self._root, before, plan.paths)
            await self._store.remove_snapshots(run_id)
            if plan.paths:
                return plan

        return UndoPlan()
