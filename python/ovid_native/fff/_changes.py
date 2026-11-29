import time
from dataclasses import dataclass
from threading import Lock

from ovid_native.workspace.events import WorkspaceChangeEvent


@dataclass(frozen=True, slots=True)
class FffPendingChanges:
    paths: list[tuple[str, bool]]
    reported_revision: int
    settle_from: float | None


class FffChangeQueue:
    """Collects workspace changes between FFF queries. A path pair holds `True` when the file no longer exists."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._paths: list[tuple[str, bool]] = []
        self._reported_revision = 0
        self._settle_from: float | None = None

    def record(self, event: WorkspaceChangeEvent) -> None:
        with self._lock:
            self._reported_revision = max(self._reported_revision, event.revision)
            if event.operation == 'invalidate':
                self._settle_from = time.monotonic()
                return
            self._paths.append((event.path, event.operation in ('delete', 'move')))
            if event.operation == 'move' and event.destination is not None:
                self._paths.append((event.destination, False))

    def take(self) -> FffPendingChanges:
        with self._lock:
            pending = FffPendingChanges(
                paths=self._paths,
                reported_revision=self._reported_revision,
                settle_from=self._settle_from,
            )
            self._paths = []
            self._settle_from = None
        return pending
