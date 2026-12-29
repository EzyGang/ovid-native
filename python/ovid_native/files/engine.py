from collections.abc import Callable, Sequence
from pathlib import Path
from typing import cast

from ovid_native import _native
from ovid_native.execution import run_native, run_native_translated
from ovid_native.files import _mapping
from ovid_native.files.byte_reads import WorkspaceBytesReadRequest, WorkspaceBytesReadResult
from ovid_native.files.edit_modes import WorkspaceMutation
from ovid_native.files.hashline import parse_hashline
from ovid_native.files.models import (
    ApplyPatchEditRequest,
    HashlineEditRequest,
    PatchEditRequest,
    ReplaceEditRequest,
    WorkspaceDeleteRequest,
    WorkspaceDirectoryReadRequest,
    WorkspaceDirectoryTreeReadRequest,
    WorkspaceEditResult,
    WorkspaceFileChange,
    WorkspaceFileReadRequest,
    WorkspaceMoveRequest,
    WorkspaceReadDirectoryResult,
    WorkspaceReadDirectoryTreeResult,
    WorkspaceReadFileResult,
    WorkspaceReadRequest,
    WorkspaceReadResult,
    WorkspaceWriteRequest,
    WorkspaceWriteResult,
)
from ovid_native.workspace._native_workspace import ensure_workspace_open
from ovid_native.workspace.errors import (
    _ERROR_TRANSLATOR,
    WorkspacePathError,
    WorkspaceReadError,
    translate_native_workspace_error,
)
from ovid_native.workspace.models import WorkspaceSessionId
from ovid_native.workspace.observations import NativeWorkspaceChangeEvents


class WorkspaceFilesEngine:
    def __init__(
        self,
        workspace: _native.NativeWorkspace,
        files: _native.NativeFilesState,
        *,
        session_id: WorkspaceSessionId,
        change_events: NativeWorkspaceChangeEvents,
    ) -> None:
        self._workspace = workspace
        self._files = files
        self._session_id = session_id
        self._change_events = change_events

    async def read(self, request: WorkspaceReadRequest) -> WorkspaceReadResult:
        try:
            return await self.read_file(WorkspaceFileReadRequest(path=request.path, ranges=request.ranges))
        except WorkspacePathError as file_error:
            if request.ranges:
                raise WorkspaceReadError('Directory reads do not accept line ranges') from file_error
            try:
                return await self.list_directory(
                    WorkspaceDirectoryReadRequest(path=request.path, depth=request.directory_depth)
                )
            except WorkspacePathError:
                raise file_error from None

    async def read_file(self, request: WorkspaceFileReadRequest) -> WorkspaceReadFileResult:
        ranges = [(line_range.start, line_range.end) for line_range in request.ranges]
        native = await self._read(
            lambda: _native.read_workspace_file(self._workspace, request.path, ranges, request.max_rendered_bytes)
        )
        return _mapping.convert_file_read(native, session_id=self._session_id)

    async def read_bytes(self, request: WorkspaceBytesReadRequest) -> WorkspaceBytesReadResult:
        path, data, size = await self._read(
            lambda: _native.read_workspace_bytes(self._workspace, request.path, request.max_bytes, request.prefix)
        )
        return WorkspaceBytesReadResult(path=path, data=data, size=size)

    async def list_directory(self, request: WorkspaceDirectoryReadRequest) -> WorkspaceReadDirectoryResult:
        return _mapping.convert_directory(
            await self._read(lambda: _native.list_workspace_directory(self._workspace, request.path, request.depth))
        )

    async def read_directory_tree(self, request: WorkspaceDirectoryTreeReadRequest) -> WorkspaceReadDirectoryTreeResult:
        native = await self._read(
            lambda: _native.read_workspace_directory_tree(
                self._workspace, request.path, request.depth, request.child_limit
            )
        )
        return _mapping.convert_directory_tree(native)

    async def write_file(self, request: WorkspaceWriteRequest) -> WorkspaceWriteResult:
        return await self._change(
            lambda cancellation: _native.write_workspace_file(self._files, request.path, request.content, cancellation),
            WorkspaceWriteResult,
        )

    async def delete_file(self, request: WorkspaceDeleteRequest) -> WorkspaceWriteResult:
        return await self._change(
            lambda cancellation: _native.delete_workspace_file(self._files, request.path, cancellation),
            WorkspaceWriteResult,
        )

    async def move_file(self, request: WorkspaceMoveRequest) -> WorkspaceWriteResult:
        return await self._change(
            lambda cancellation: _native.move_workspace_file(
                self._files, request.path, request.destination, cancellation
            ),
            WorkspaceWriteResult,
        )

    async def replace(
        self, request: ReplaceEditRequest, *, mutation: WorkspaceMutation | None = None
    ) -> WorkspaceEditResult:
        captured = self._capture(mutation, mode='replace')
        replacement = (request.old_string, request.new_string, request.replace_all)
        return await self._change(
            lambda cancellation: _native.replace_workspace_text(
                self._files, captured, request.path, replacement, cancellation
            ),
            WorkspaceEditResult,
        )

    async def patch(
        self, request: PatchEditRequest, *, mutation: WorkspaceMutation | None = None
    ) -> WorkspaceEditResult:
        captured = self._capture(mutation, mode='patch')
        edits: list[tuple[str, str | None, str | None]] = [
            (entry.operation, entry.diff, entry.destination) for entry in request.edits
        ]
        return await self._change(
            lambda cancellation: _native.patch_workspace_file(self._files, captured, request.path, edits, cancellation),
            WorkspaceEditResult,
        )

    async def apply_patch(
        self, request: ApplyPatchEditRequest, *, mutation: WorkspaceMutation | None = None
    ) -> WorkspaceEditResult:
        captured = self._capture(mutation, mode='apply_patch')
        return await self._change(
            lambda cancellation: _native.apply_workspace_patch(self._files, captured, request.input, cancellation),
            WorkspaceEditResult,
        )

    async def apply_hashline(
        self, request: HashlineEditRequest, *, mutation: WorkspaceMutation | None = None
    ) -> WorkspaceEditResult:
        captured = self._capture(mutation, mode='hashline')
        sections = parse_hashline(request.input)
        return await self._change(
            lambda cancellation: _native.apply_workspace_hashline(self._files, captured, sections, cancellation),
            WorkspaceEditResult,
        )

    def _capture(self, mutation: WorkspaceMutation | None, *, mode: str) -> _native.NativeWorkspaceMutation:
        if mutation is not None:
            return cast(_native.NativeWorkspaceMutation, mutation)
        return _native.capture_files_mutation(self._files, mode)

    async def _read[Native](self, operation: Callable[[], Native]) -> Native:
        ensure_workspace_open(self._workspace)
        return await run_native_translated(operation, translator=_ERROR_TRANSLATOR)

    async def _change[Result: WorkspaceEditResult](
        self,
        operation: Callable[[_native.NativeWorkspaceCancellation], _native.NativeWorkspaceEditResult],
        result_type: type[Result],
    ) -> Result:
        ensure_workspace_open(self._workspace)
        cancellation = _native.NativeWorkspaceCancellation()
        try:
            native = await run_native(lambda: operation(cancellation), cancellation=cancellation)
        except _native.NativeWorkspacePartialCommitError as error:
            _, _, _, landed = error.args
            self._publish_changes(
                [_mapping.convert_file_change(change, session_id=self._session_id) for change in landed]
            )
            raise translate_native_workspace_error(error) from error
        except _ERROR_TRANSLATOR.native_errors as error:
            raise translate_native_workspace_error(error) from error

        result = _mapping.convert_edit_result(native, result_type, session_id=self._session_id)
        self._publish_changes(result.changes)
        return result

    def _publish_changes(self, changes: Sequence[WorkspaceFileChange]) -> None:
        """Publish the part of each change that is in the workspace. An absolute path is outside of it."""
        for change in changes:
            path, operation, destination = change.path, change.operation, change.destination
            if destination is not None and Path(destination).is_absolute():
                operation, destination = 'delete', None
            if Path(path).is_absolute():
                if destination is None:
                    continue
                path, operation, destination = destination, 'create', None
            self._change_events.publish(
                path=path,
                operation=operation,
                destination=destination,
                generation=change.file_generation,
                revision=change.revision,
            )
