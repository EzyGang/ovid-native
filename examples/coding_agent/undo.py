from pathlib import Path

from ovid_core.models import BaseModel
from ovid_core.runtime import ConversationId
from ovid_core.server import AuthorizationResult, RequestContext
from pydantic import JsonValue

from coding_agent.store import SqliteStore
from ovid_native.snapshots.models import SnapshotStore
from ovid_native.snapshots.undo import UndoPlan, plan_undo


class UndoArguments(BaseModel):
    conversation_id: ConversationId


class UndoCommand:
    """Restore the files that the last run with file changes changed. With conflicts, change nothing."""

    def __init__(self, *, root: Path, store: SqliteStore, snapshots: SnapshotStore) -> None:
        self._root = root
        self._store = store
        self._snapshots = snapshots

    async def __call__(
        self, context: RequestContext, authorization: AuthorizationResult, arguments: JsonValue, /
    ) -> JsonValue:
        plan = await self._undo(UndoArguments.model_validate(arguments).conversation_id)

        return plan.model_dump(mode='json')

    async def _undo(self, conversation_id: ConversationId) -> UndoPlan:
        recorded = await self._store.load_snapshots(conversation_id)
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
