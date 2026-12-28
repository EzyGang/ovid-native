from abc import abstractmethod
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Protocol

from ovid_core.errors import AgentRunError
from ovid_core.models import BaseModel
from ovid_core.runtime import ConversationId, RunId
from ovid_core.server import CommandRegistration, ConversationArguments, build_command_handler, register_command

from ovid_native.snapshots.hook import SnapshotHook
from ovid_native.snapshots.models import RunSnapshot, SnapshotStore


class UndoPlan(BaseModel):
    """The `paths` to restore from `snapshot_id`. Each conflict is one of them that changed after the last run."""

    snapshot_id: str | None = None
    paths: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()


class SnapshotRecords(Protocol):
    """The snapshots that `SnapshotHook` gave to its `record` function. The application keeps them."""

    @abstractmethod
    async def load_snapshots(self, conversation_id: ConversationId) -> Sequence[RunSnapshot]:
        """Return the snapshots of the conversation in their recorded order."""

    @abstractmethod
    async def remove_snapshots(self, run_id: RunId) -> None:
        """Forget the snapshots of a run that is undone."""


async def plan_undo(store: SnapshotStore, *, root: Path, snapshots: Iterable[RunSnapshot]) -> UndoPlan:
    """Plan the undo of all runs in `snapshots`, which are the records of `SnapshotHook` in their recorded order.

    A run changed the paths that differ between its first and its last snapshot, so a file that the user changed
    between two runs is not in the plan. A run without an `after` snapshot compares with the workspace now, and then
    has no conflicts.
    """
    runs: dict[RunId, tuple[str, str | None]] = {}
    for item in snapshots:
        before, after = runs.get(item.run_id, (item.snapshot_id, None))
        runs[item.run_id] = (before, item.snapshot_id if item.stage == 'after' else after)
    if not runs:
        return UndoPlan()

    pairs = tuple(runs.values())
    paths = {path for before, after in pairs for path in await store.diff(root, before, after)}
    latest = pairs[-1][1]
    conflicts = paths.intersection(await store.diff(root, latest)) if latest is not None else ()

    return UndoPlan(snapshot_id=pairs[0][0], paths=tuple(sorted(paths)), conflicts=tuple(sorted(conflicts)))


async def undo_last_run(hook: SnapshotHook[Any], records: SnapshotRecords, conversation_id: ConversationId) -> UndoPlan:
    """Restore the files that the last run with file changes changed, and return the plan that is done.

    With conflicts, change nothing. An empty plan tells that no run is left to undo. The messages of the conversation
    stay, so the model still sees the changes in them.
    """
    if hook.has_unfinished_run(conversation_id):
        raise AgentRunError('The last run did not end yet.')

    recorded = await records.load_snapshots(conversation_id)
    for run_id in reversed(dict.fromkeys(snapshot.run_id for snapshot in recorded)):
        run = [snapshot for snapshot in recorded if snapshot.run_id == run_id]
        plan = await plan_undo(hook.store, root=hook.root, snapshots=run)
        if plan.conflicts:
            return plan

        await hook.store.restore(hook.root, run[0].snapshot_id, plan.paths)
        await records.remove_snapshots(run_id)
        if plan.paths:
            return plan

    return UndoPlan()


def build_undo_command(
    hook: SnapshotHook[Any], records: SnapshotRecords, *, command_id: str = 'undo'
) -> CommandRegistration:
    """Build the server command for `undo_last_run`. Its argument is `conversation_id`, and its result is the plan."""

    async def undo(arguments: ConversationArguments) -> UndoPlan:
        return await undo_last_run(hook, records, arguments.conversation_id)

    return register_command(
        command_id=command_id,
        description='Undo the last file changes',
        handler=build_command_handler(ConversationArguments, undo),
    )
