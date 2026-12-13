from typing import Literal

from ovid_native.execution import run_native
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.models import WorkspacePathChange, WorkspaceSession
from ovid_native.workspace.service import NativeWorkspaceSession

from acme_text_writer import _native


class TextWriter:
    """A workspace extension that writes text files from Rust and publishes each change to the session."""

    id = 'acme.text_writer'

    def __init__(self, session: WorkspaceSession) -> None:
        # Only a native session owns a workspace capsule.
        if not isinstance(session, NativeWorkspaceSession):
            raise WorkspaceConfigurationError('acme.text_writer requires a native workspace session')
        self._workspace = session.get_extension_workspace_v1()

    async def write_text(self, path: str, text: str) -> WorkspacePathChange:
        written, created, generation, revision = await run_native(
            lambda: _native.write_text(self._workspace.workspace, path, text)
        )
        operation: Literal['create', 'update'] = 'create' if created else 'update'
        self._workspace.changes.publish(path=written, operation=operation, generation=generation, revision=revision)
        return WorkspacePathChange(path=written, operation=operation, revision=revision)

    def hold_write_lock(self) -> _native.HeldWriteLock:
        return _native.hold_write_lock(self._workspace.workspace)

    async def close(self) -> None:
        return None
