from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol


if TYPE_CHECKING:
    from ovid_native.workspace.models import WorkspaceSession


class WorkspaceExtension(Protocol):
    @property
    def id(self) -> str: ...

    async def close(self) -> None: ...


type WorkspaceExtensionFactory = Callable[[WorkspaceSession], WorkspaceExtension]
