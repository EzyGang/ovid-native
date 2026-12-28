from collections.abc import Iterable
from pathlib import Path

from ovid_core.models import BaseModel
from ovid_core.runtime import RunId

from ovid_native.snapshots.models import RunSnapshot, SnapshotStore


class UndoPlan(BaseModel):
    """The `paths` to restore from `snapshot_id`. Each conflict is one of them that changed after the last run."""

    snapshot_id: str | None = None
    paths: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()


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
