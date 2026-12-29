from pathlib import Path

from ovid_native import _native
from ovid_native.runtime import ensure_native_compatibility
from ovid_native.workspace.errors import WorkspaceClosedError


def create_native_workspace(
    root: Path,
    *,
    error: type[Exception],
    state_dir: Path | None = None,
) -> _native.NativeWorkspace:
    ensure_native_compatibility()
    try:
        return _native.create_workspace(str(root), state_dir)
    except ValueError as cause:
        raise error(str(cause)) from cause


def ensure_workspace_open(workspace: _native.NativeWorkspace) -> None:
    if _native.is_workspace_closed(workspace):
        raise WorkspaceClosedError('Workspace session is closed')


def ensure_files_open(files: _native.NativeFilesState) -> None:
    if _native.is_files_state_closed(files):
        raise WorkspaceClosedError('Workspace session is closed')
