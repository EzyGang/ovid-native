from collections.abc import Sequence
from pathlib import Path

from ovid_core.models import BaseModel

from ovid_native.snapshots.models import SnapshotStore


class UndoPlan(BaseModel):
    """The `paths` to restore from `snapshot_id`. Each conflict is one of them that changed after the last run."""

    snapshot_id: str | None = None
    paths: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()


async def plan_undo(store: SnapshotStore, *, root: Path, runs: Sequence[tuple[str, str | None]]) -> UndoPlan:
    """Plan the undo of `runs`, each given as its `before` and its last `after` snapshot, in start order.

    A run changed the paths that differ between its two snapshots, so a file that the user changed between two runs is
    not in the plan. A run without an `after` snapshot compares with the workspace now, and then has no conflicts.
    """
    if not runs:
        return UndoPlan()

    paths = {path for before, after in runs for path in await store.diff(root, before, after)}
    latest = runs[-1][1]
    conflicts = paths.intersection(await store.diff(root, latest)) if latest is not None else ()

    return UndoPlan(snapshot_id=runs[0][0], paths=tuple(sorted(paths)), conflicts=tuple(sorted(conflicts)))
