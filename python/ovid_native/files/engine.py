from collections.abc import Callable
from typing import Literal, cast

from ovid_native import _native
from ovid_native.execution import run_native
from ovid_native.files.byte_reads import WorkspaceBytesReadRequest, WorkspaceBytesReadResult
from ovid_native.files.models import (
    WorkspaceDirectoryEntry,
    WorkspaceDirectoryReadRequest,
    WorkspaceDirectoryTreeLine,
    WorkspaceDirectoryTreeReadRequest,
    WorkspaceFileReadRequest,
    WorkspaceReadDirectoryResult,
    WorkspaceReadDirectoryTreeResult,
    WorkspaceReadFileResult,
    WorkspaceReadRequest,
    WorkspaceReadResult,
)
from ovid_native.files.results import convert_rendered_line
from ovid_native.files.workflows import WorkspaceFilesWorkflows
from ovid_native.workspace.errors import (
    _ERROR_TRANSLATOR,
    WorkspacePathError,
    WorkspaceReadError,
    translate_native_workspace_error,
)
from ovid_native.workspace.models import WorkspaceSessionId
from ovid_native.workspace.observations import NativeWorkspaceChangeEvents


class WorkspaceFilesEngine(WorkspaceFilesWorkflows):
    def __init__(
        self,
        workspace: _native.NativeWorkspace,
        files: _native.NativeFilesState,
        *,
        session_id: WorkspaceSessionId,
        change_events: NativeWorkspaceChangeEvents,
    ) -> None:
        super().__init__(workspace, files, session_id=session_id, change_events=change_events)
        self._session_id = session_id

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
        native_ranges = [(line_range.start, line_range.end) for line_range in request.ranges]
        native = await self._call(
            lambda: _native.read_workspace_file(
                self._workspace, request.path, native_ranges, request.max_rendered_bytes
            )
        )
        path, receipt, lines, total_lines, complete, editable, total_bytes, observation_limit, serialization = native
        return WorkspaceReadFileResult(
            path=path,
            observation=None if receipt is None else self._convert_receipt(receipt),
            lines=tuple(convert_rendered_line(line) for line in lines),
            total_lines=total_lines,
            complete_presentation=complete,
            editable=editable,
            total_bytes=total_bytes,
            observation_limit=observation_limit,
            serialization=(
                None
                if serialization is None
                else {'bom': serialization[0], 'line_ending': serialization[1], 'terminal_newline': serialization[2]}
            ),
        )

    async def read_bytes(self, request: WorkspaceBytesReadRequest) -> WorkspaceBytesReadResult:
        path, data, size = await self._call(
            lambda: _native.read_workspace_bytes(self._workspace, request.path, request.max_bytes, request.prefix)
        )
        return WorkspaceBytesReadResult(path=path, data=data, size=size)

    async def list_directory(self, request: WorkspaceDirectoryReadRequest) -> WorkspaceReadDirectoryResult:
        native = await self._call(
            lambda: _native.list_workspace_directory(self._workspace, request.path, request.depth)
        )
        path, entries, truncated = native
        return WorkspaceReadDirectoryResult(
            path=path,
            entries=tuple(
                WorkspaceDirectoryEntry(
                    path=entry[0],
                    kind=cast(Literal['file', 'directory', 'symlink'], entry[1]),
                    size=entry[2],
                )
                for entry in entries
            ),
            truncated=truncated,
        )

    async def read_directory_tree(
        self,
        request: WorkspaceDirectoryTreeReadRequest,
    ) -> WorkspaceReadDirectoryTreeResult:
        native = await self._call(
            lambda: _native.read_workspace_directory_tree(
                self._workspace,
                request.path,
                request.depth,
                request.child_limit,
            )
        )
        path, lines, child_limit, scanned_entries, limited_directories, omitted_entries, scan_truncated = native
        return WorkspaceReadDirectoryTreeResult(
            path=path,
            lines=tuple(
                WorkspaceDirectoryTreeLine(
                    depth=line[0],
                    name=line[1],
                    kind=line[2],
                    omitted_entries=line[3],
                )
                for line in lines
            ),
            child_limit=child_limit,
            scanned_entries=scanned_entries,
            limited_directories=limited_directories,
            omitted_entries=omitted_entries,
            scan_truncated=scan_truncated,
        )

    async def _call[Result](self, operation: Callable[[], Result]) -> Result:
        self._ensure_open()
        try:
            return await run_native(operation)
        except _ERROR_TRANSLATOR.native_errors as error:
            raise translate_native_workspace_error(error) from error
