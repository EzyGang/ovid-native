from abc import abstractmethod
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Protocol

from ovid_core.errors import AgentRunError
from ovid_core.models import BaseModel
from ovid_core.persistence import ConversationTree, get_turns
from ovid_core.runtime import ConversationId, RunId
from ovid_core.server import CommandRegistration, ConversationArguments, build_command_handler, register_command

from ovid_native.snapshots.hook import SnapshotHook
from ovid_native.snapshots.models import RunSnapshot, SnapshotStore


class UndoPlan(BaseModel):
    """The `paths` to restore from `snapshot_id`. Each conflict is one of them that also changed outside the runs."""

    snapshot_id: str | None = None
    paths: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()


class SnapshotRecords(Protocol):
    """The snapshots that `SnapshotHook` gave to its `record` function, and the conversation of their runs.

    The application keeps both. A `ConversationTreeStore` already has `load_tree`.
    """

    @abstractmethod
    async def load_tree(self, conversation_id: ConversationId) -> ConversationTree:
        """Return the conversation, which tells the runs that belong to one turn."""

    @abstractmethod
    async def load_snapshots(self, conversation_id: ConversationId) -> Sequence[RunSnapshot]:
        """Return the snapshots of the conversation in their recorded order."""

    @abstractmethod
    async def remove_snapshots(self, run_id: RunId) -> None:
        """Forget the snapshots of a run that is undone."""


async def plan_undo(store: SnapshotStore, *, root: Path, snapshots: Iterable[RunSnapshot]) -> UndoPlan:
    """Plan the undo of all runs in `snapshots`, which are the records of `SnapshotHook` in their recorded order.

    A run changed the paths that differ between its first and its last snapshot, so a file that only the user changed
    between two runs is not in the plan. A file of the plan that somebody else changed after one of the runs is a
    conflict, because `snapshot_id` does not hold that change. A run without an `after` snapshot compares with the
    workspace now, and no change after it is a conflict.
    """
    runs: dict[RunId, tuple[str, str | None]] = {}
    for item in snapshots:
        before, after = runs.get(item.run_id, (item.snapshot_id, None))
        runs[item.run_id] = (before, item.snapshot_id if item.stage == 'after' else after)
    if not runs:
        return UndoPlan()

    pairs = tuple(runs.values())
    paths = {path for before, after in pairs for path in await store.diff(root, before, after)}
    following = (*(before for before, _ in pairs[1:]), None)
    changed_outside = {
        path
        for (_, after), before in zip(pairs, following, strict=True)
        if after is not None
        for path in await store.diff(root, after, before)
    }

    return UndoPlan(
        snapshot_id=pairs[0][0], paths=tuple(sorted(paths)), conflicts=tuple(sorted(paths & changed_outside))
    )


async def undo_last_turn(
    hook: SnapshotHook[Any], records: SnapshotRecords, conversation_id: ConversationId
) -> UndoPlan:
    """Restore the files that the last turn with file changes changed, and return the plan that is done.

    A turn is a prompt with all runs that continue it, for example after an approval, as `get_turns` tells.
    With conflicts, change nothing. An empty plan tells that no turn is left to undo. The messages of the conversation
    stay, so the model still sees the changes in them.
    """
    if hook.has_unfinished_run(conversation_id):
        raise AgentRunError('The last run did not end yet.')

    turns = get_turns(await records.load_tree(conversation_id))
    recorded = await records.load_snapshots(conversation_id)
    while recorded:
        last = recorded[-1].run_id
        runs = next((turn.run_ids for turn in turns if last in turn.run_ids), (last,))
        undone = [snapshot for snapshot in recorded if snapshot.run_id in runs]
        plan = await plan_undo(hook.store, root=hook.root, snapshots=undone)
        if plan.conflicts:
            return plan

        await hook.store.restore(hook.root, undone[0].snapshot_id, plan.paths)
        for run_id in runs:
            await records.remove_snapshots(run_id)
        if plan.paths:
            return plan
        recorded = [snapshot for snapshot in recorded if snapshot.run_id not in runs]

    return UndoPlan()


def build_undo_command(
    hook: SnapshotHook[Any], records: SnapshotRecords, *, command_id: str = 'undo'
) -> CommandRegistration:
    """Build the server command for `undo_last_turn`. Its argument is `conversation_id`, and its result is the plan."""

    async def undo(arguments: ConversationArguments) -> UndoPlan:
        return await undo_last_turn(hook, records, arguments.conversation_id)

    return register_command(
        command_id=command_id,
        description='Undo the last file changes',
        handler=build_command_handler(ConversationArguments, undo),
    )
