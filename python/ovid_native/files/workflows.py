from collections.abc import Callable
from typing import cast

from ovid_native import _native
from ovid_native.execution import run_native
from ovid_native.files.edit_modes import WorkspaceMutation
from ovid_native.files.hashline import parse_hashline
from ovid_native.files.models import (
    ApplyPatchEditRequest,
    HashlineEditRequest,
    PatchEditRequest,
    ReplaceEditRequest,
    WorkspaceCreateRequest,
    WorkspaceDeleteRequest,
    WorkspaceEditResult,
    WorkspaceMoveRequest,
    WorkspaceReplaceRequest,
    WorkspaceWriteResult,
)
from ovid_native.files.results import WorkspaceEditResultMapper
from ovid_native.workspace.errors import _ERROR_TRANSLATOR, WorkspaceClosedError, translate_native_workspace_error
from ovid_native.workspace.models import WorkspaceSessionId
from ovid_native.workspace.observations import NativeWorkspaceChangeEvents


class WorkspaceFilesWorkflows(WorkspaceEditResultMapper):
    def __init__(
        self,
        workspace: _native.NativeWorkspace,
        files: _native.NativeFilesState,
        *,
        session_id: WorkspaceSessionId,
        change_events: NativeWorkspaceChangeEvents,
    ) -> None:
        super().__init__(_session_id=session_id, _change_events=change_events)
        self._workspace = workspace
        self._files = files

    async def create_file(self, request: WorkspaceCreateRequest) -> WorkspaceWriteResult:
        return await self._write(
            lambda cancellation: _native.create_workspace_file(
                self._files,
                request.path,
                request.content,
                request.create_parents,
                cancellation,
            )
        )

    async def replace_file(self, request: WorkspaceReplaceRequest) -> WorkspaceWriteResult:
        return await self._write(
            lambda cancellation: _native.replace_workspace_file(
                self._files,
                request.path,
                request.content,
                request.expected_observation,
                cancellation,
            )
        )

    async def delete_file(self, request: WorkspaceDeleteRequest) -> WorkspaceWriteResult:
        return await self._write(
            lambda cancellation: _native.delete_workspace_file(self._files, request.path, cancellation)
        )

    async def move_file(self, request: WorkspaceMoveRequest) -> WorkspaceWriteResult:
        return await self._write(
            lambda cancellation: _native.move_workspace_file(
                self._files,
                request.path,
                request.destination,
                cancellation,
            )
        )

    async def replace(
        self,
        request: ReplaceEditRequest,
        *,
        mutation: WorkspaceMutation | None = None,
    ) -> WorkspaceEditResult:
        captured = self._capture(mutation, mode='replace')
        native = await self._mutate(
            lambda cancellation: _native.replace_workspace_text(
                self._files,
                captured,
                request.path,
                (request.old_string, request.new_string, request.replace_all),
                cancellation,
            )
        )
        return self._convert_edit_result(native)

    async def patch(
        self,
        request: PatchEditRequest,
        *,
        mutation: WorkspaceMutation | None = None,
    ) -> WorkspaceEditResult:
        captured = self._capture(mutation, mode='patch')
        edits: list[tuple[str, str | None, str | None]] = [
            (entry.operation, entry.diff, entry.destination) for entry in request.edits
        ]
        native = await self._mutate(
            lambda cancellation: _native.patch_workspace_file(
                self._files,
                captured,
                request.path,
                edits,
                cancellation,
            )
        )
        return self._convert_edit_result(native)

    async def apply_patch(
        self,
        request: ApplyPatchEditRequest,
        *,
        mutation: WorkspaceMutation | None = None,
    ) -> WorkspaceEditResult:
        captured = self._capture(mutation, mode='apply_patch')
        native = await self._mutate(
            lambda cancellation: _native.apply_workspace_patch(
                self._files,
                captured,
                request.input,
                cancellation,
            )
        )
        return self._convert_edit_result(native)

    async def apply_hashline(
        self,
        request: HashlineEditRequest,
        *,
        mutation: WorkspaceMutation | None = None,
    ) -> WorkspaceEditResult:
        captured = self._capture(mutation, mode='hashline')
        sections = parse_hashline(request.input)
        native = await self._mutate(
            lambda cancellation: _native.apply_workspace_hashline(
                self._files,
                captured,
                sections,
                cancellation,
            )
        )
        return self._convert_edit_result(native)

    def _capture(self, mutation: WorkspaceMutation | None, *, mode: str) -> _native.NativeWorkspaceMutation:
        if mutation is not None:
            return cast(_native.NativeWorkspaceMutation, mutation)
        return _native.capture_files_mutation(self._files, mode)

    async def _write(
        self,
        operation: Callable[[_native.NativeWorkspaceCancellation], _native.NativeWorkspaceEditResult],
    ) -> WorkspaceWriteResult:
        return self._convert_write_result(await self._mutate(operation))

    async def _mutate[Result](
        self,
        operation: Callable[[_native.NativeWorkspaceCancellation], Result],
    ) -> Result:
        cancellation = _native.NativeWorkspaceCancellation()
        self._ensure_open()
        try:
            return await run_native(lambda: operation(cancellation), cancellation=cancellation)
        except _native.NativeWorkspacePartialCommitError as error:
            _, _, _, native_changes = error.args
            self._publish_changes(tuple(self._convert_change(change) for change in native_changes))
            raise translate_native_workspace_error(error) from error
        except _ERROR_TRANSLATOR.native_errors as error:
            raise translate_native_workspace_error(error) from error

    def _ensure_open(self) -> None:
        if _native.is_workspace_closed(self._workspace):
            raise WorkspaceClosedError('Workspace session is closed')
