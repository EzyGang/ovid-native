from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from ovid_core.models import BaseModel, BaseRootModel
from pydantic import Field


if TYPE_CHECKING:
    from ovid_native.ast.models import (
        AstRewriteApplyRequest,
        AstRewriteApplyResult,
        AstRewritePreview,
        AstRewritePreviewRequest,
        AstSearchRequest,
        AstSearchResult,
    )
    from ovid_native.command.models import (
        CommandJobSignal,
        WorkspaceCommandJobRequest,
        WorkspaceCommandJobSnapshot,
        WorkspaceCommandRequest,
        WorkspaceCommandResult,
    )
    from ovid_native.fff.models import (
        FffFindRequest,
        FffFindResult,
        FffGrepRequest,
        FffGrepResult,
        FffIndexStatus,
        FffMultiGrepRequest,
    )
    from ovid_native.files.byte_reads import WorkspaceBytesReadRequest, WorkspaceBytesReadResult
    from ovid_native.files.edit_modes import EditModeProvider, EditModeState, WorkspaceMutation
    from ovid_native.files.models import (
        ApplyPatchEditRequest,
        HashlineEditRequest,
        PatchEditRequest,
        ReplaceEditRequest,
        WorkspaceDeleteRequest,
        WorkspaceDirectoryReadRequest,
        WorkspaceDirectoryTreeReadRequest,
        WorkspaceEditResult,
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
    from ovid_native.files.policy import EditPolicyState
    from ovid_native.search.models import GlobRequest, GlobResult, GrepRequest, GrepResult
    from ovid_native.workspace.observations import WorkspaceChangeEvents, WorkspaceObservationService
    from ovid_native.workspace.policy import WorkspacePolicyState
from ovid_native.workspace.operations import WorkspaceOperation


class WorkspaceSessionId(BaseRootModel[str]):
    pass


class WorkspaceScanOptions(BaseModel):
    paths: tuple[str, ...] = ('.',)
    include_hidden: bool = False
    respect_gitignore: bool = True
    exclude_directories: tuple[str, ...] = ('node_modules',)


class WorkspacePathChange(BaseModel):
    path: str
    operation: Literal['create', 'update', 'delete', 'move', 'invalidate']
    destination: str | None = None
    revision: int = Field(ge=1)


class WorkspaceRecoveryReport(BaseModel):
    """Paths that recovery returned to their pre-images or left untouched as conflicts. It never holds file content."""

    mutation_id: str
    restored: tuple[str, ...]
    conflicts: tuple[str, ...]


class WorkspaceCommandProvider(Protocol):
    async def execute(self, request: WorkspaceCommandRequest) -> WorkspaceCommandResult: ...


class WorkspaceCommandJobsProvider(Protocol):
    async def start(self, request: WorkspaceCommandJobRequest) -> WorkspaceCommandJobSnapshot: ...
    async def poll(self, job_id: int, *, offset: int = 0, strip_ansi: bool = False) -> WorkspaceCommandJobSnapshot: ...
    async def write(self, job_id: int, data: str) -> None: ...
    async def resize(self, job_id: int, *, cols: int, rows: int) -> None: ...
    async def signal(self, job_id: int, signal: CommandJobSignal) -> None: ...
    async def wait(
        self, job_id: int, *, timeout_seconds: float, offset: int = 0, strip_ansi: bool = False
    ) -> WorkspaceCommandJobSnapshot: ...
    async def list(self) -> tuple[WorkspaceCommandJobSnapshot, ...]: ...


class WorkspaceFilesProvider(Protocol):
    async def read(self, request: WorkspaceReadRequest) -> WorkspaceReadResult: ...

    async def read_file(self, request: WorkspaceFileReadRequest) -> WorkspaceReadFileResult: ...

    async def read_bytes(self, request: WorkspaceBytesReadRequest) -> WorkspaceBytesReadResult: ...

    async def list_directory(self, request: WorkspaceDirectoryReadRequest) -> WorkspaceReadDirectoryResult: ...
    async def read_directory_tree(
        self, request: WorkspaceDirectoryTreeReadRequest
    ) -> WorkspaceReadDirectoryTreeResult: ...

    async def write_file(self, request: WorkspaceWriteRequest) -> WorkspaceWriteResult: ...

    async def delete_file(self, request: WorkspaceDeleteRequest) -> WorkspaceWriteResult: ...

    async def move_file(self, request: WorkspaceMoveRequest) -> WorkspaceWriteResult: ...

    async def replace(
        self, request: ReplaceEditRequest, *, mutation: WorkspaceMutation | None = None
    ) -> WorkspaceEditResult: ...

    async def patch(
        self, request: PatchEditRequest, *, mutation: WorkspaceMutation | None = None
    ) -> WorkspaceEditResult: ...

    async def apply_patch(
        self, request: ApplyPatchEditRequest, *, mutation: WorkspaceMutation | None = None
    ) -> WorkspaceEditResult: ...

    async def apply_hashline(
        self, request: HashlineEditRequest, *, mutation: WorkspaceMutation | None = None
    ) -> WorkspaceEditResult: ...


class WorkspaceSearchProvider(Protocol):
    async def glob(self, request: GlobRequest) -> GlobResult: ...

    async def grep(self, request: GrepRequest) -> GrepResult: ...


class WorkspaceAstProvider(Protocol):
    async def search(self, request: AstSearchRequest) -> AstSearchResult: ...

    async def preview_rewrite(self, request: AstRewritePreviewRequest) -> AstRewritePreview: ...

    async def apply_rewrite(self, request: AstRewriteApplyRequest) -> AstRewriteApplyResult: ...

    async def list_rewrite_paths(self, proposal_id: str) -> tuple[str, ...]:
        """Return the workspace path of each file that the proposal changes, and keep the proposal pending.

        Raises `AstProposalNotFoundError` for an unknown proposal.
        """


class WorkspaceFffProvider(Protocol):
    async def start(self) -> FffIndexStatus: ...
    async def wait_ready(self, *, timeout_seconds: float | None = None) -> FffIndexStatus: ...

    async def find(self, request: FffFindRequest) -> FffFindResult: ...

    async def grep(self, request: FffGrepRequest) -> FffGrepResult: ...

    async def grep_multiple(self, request: FffMultiGrepRequest) -> FffGrepResult: ...

    async def close(self) -> None: ...


class WorkspaceViewPurpose(StrEnum):
    SEARCH = 'search'
    AST = 'ast'
    FFF = 'fff'


class WorkspaceView(BaseModel):
    root: Path
    revision: str
    read_only: bool


class WorkspaceViewProvider(Protocol):
    def acquire_view(self, purpose: WorkspaceViewPurpose) -> AbstractAsyncContextManager[WorkspaceView]:
        """Acquires a stable view that coordinates operations for its lifetime."""

    async def get_current_revision(self, purpose: WorkspaceViewPurpose) -> str:
        """Returns the current revision without acquiring another view."""


class WorkspaceSession(Protocol):
    @property
    def id(self) -> WorkspaceSessionId: ...

    @property
    def operations(self) -> frozenset[WorkspaceOperation]: ...

    @property
    def features(self) -> frozenset[str]: ...

    @property
    def root(self) -> Path | None: ...

    @property
    def edit_mode(self) -> EditModeState: ...

    @property
    def edit_mode_providers(self) -> tuple[EditModeProvider, ...]: ...

    @property
    def edit_policy(self) -> EditPolicyState: ...

    @property
    def policy(self) -> WorkspacePolicyState: ...

    @property
    def command(self) -> WorkspaceCommandProvider: ...

    @property
    def command_jobs(self) -> WorkspaceCommandJobsProvider: ...

    @property
    def files(self) -> WorkspaceFilesProvider: ...

    @property
    def observations(self) -> WorkspaceObservationService: ...

    @property
    def change_events(self) -> WorkspaceChangeEvents: ...

    @property
    def search(self) -> WorkspaceSearchProvider: ...

    @property
    def ast(self) -> WorkspaceAstProvider: ...

    @property
    def view(self) -> WorkspaceViewProvider: ...

    @property
    def fff(self) -> WorkspaceFffProvider: ...

    def follow_changes(self, source: WorkspaceSession) -> None: ...

    def get_extension[Extension](self, extension_id: str, type_: type[Extension]) -> Extension: ...

    async def close(self) -> None: ...
