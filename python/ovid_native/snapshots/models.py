from abc import abstractmethod
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, Protocol

from ovid_core.models import BaseModel
from ovid_core.runtime import ConversationId, RunId


class RunSnapshot(BaseModel):
    """A workspace snapshot that precedes the first file change of a run, or that follows the run."""

    conversation_id: ConversationId
    run_id: RunId
    stage: Literal['before', 'after']
    snapshot_id: str


class SnapshotStore(Protocol):
    """Keep the files of a workspace at a point in time. Each path is relative to `root` and uses `/`.

    Every method raises `SnapshotError` when the store cannot do its work.
    """

    @abstractmethod
    def is_available(self, root: Path) -> bool:
        """Tell whether this host has what the store needs for the workspace."""

    @abstractmethod
    async def snapshot(self, root: Path) -> str:
        """Store the present files of the workspace, and return the ID of the snapshot."""

    @abstractmethod
    async def diff(self, root: Path, old: str, new: str | None = None) -> tuple[str, ...]:
        """Return the paths that differ between two snapshots. Without `new`, compare with the workspace now.

        A file that a snapshot could not hold, for example an ignored file, is not a difference.
        """

    @abstractmethod
    async def restore(self, root: Path, snapshot_id: str, paths: Sequence[str]) -> tuple[str, ...] | None:
        """Give each path its state in the snapshot. Remove a path that did not exist then.

        Return the paths that stay as they are, because the store cannot restore them. `None` tells that it restored
        all of them. An error before the first change is better than a restore of some paths.
        """
