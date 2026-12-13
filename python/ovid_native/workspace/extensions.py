from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal, Protocol

from ovid_native import _native
from ovid_native.workspace.errors import WorkspacePathError
from ovid_native.workspace.events import NativeWorkspaceChangeEvents


if TYPE_CHECKING:
    from ovid_native.workspace.models import WorkspaceSession


class WorkspaceExtension(Protocol):
    @property
    def id(self) -> str: ...

    async def close(self) -> None: ...


type WorkspaceExtensionFactory = Callable[[WorkspaceSession], WorkspaceExtension]


class WorkspaceChangePublisher:
    """Publishes the writes of a Rust extension as session change events, for example to FFF in `watch` mode."""

    def __init__(self, events: NativeWorkspaceChangeEvents) -> None:
        self._events = events

    def publish(
        self,
        *,
        path: str,
        operation: Literal['create', 'update', 'delete', 'move', 'invalidate'],
        generation: int,
        revision: int,
        destination: str | None = None,
    ) -> None:
        self._events.publish(
            path=_validate_relative_path(path),
            operation=operation,
            destination=None if destination is None else _validate_relative_path(destination),
            generation=generation,
            revision=revision,
        )


@dataclass(frozen=True, slots=True)
class ExtensionWorkspace:
    """The shared workspace of a rooted native session for a Rust extension that uses capsule ABI v1."""

    workspace: _native.NativeWorkspace
    changes: WorkspaceChangePublisher


def _validate_relative_path(path: str) -> str:
    pure = PurePosixPath(path)
    if pure.is_absolute() or '..' in pure.parts or '\\' in path or str(pure) != path:
        raise WorkspacePathError(f'Workspace change path must be a normalized relative path: {path}')
    return path
