from pathlib import Path
from types import CapsuleType
from typing import Literal

type NativeCommandResult = tuple[str, str, int, int | None, bool, int, int]
type NativeCommandReapReport = tuple[list[tuple[int, str | None, str]], int]
type NativeCommandJobSnapshot = tuple[
    int, Literal['running', 'exited', 'failed', 'timed_out', 'killed'], int | None, str, str, int, int, int, int
]
type NativeWorkspaceObservationReceipt = tuple[str, str, str, int, list[tuple[int, int]], bool]
type NativeWorkspaceRenderedLine = tuple[int, str, str]
type NativeWorkspaceTextSerialization = tuple[bool, Literal['lf', 'crlf', 'cr'], bool]
type NativeWorkspacePolicy = tuple[int, int, int, int, int]
type NativeEditPolicy = tuple[bool, float, bool, int]
type NativeWorkspaceFileRead = tuple[
    str,
    NativeWorkspaceObservationReceipt | None,
    list[NativeWorkspaceRenderedLine],
    int,
    bool,
    bool,
    int,
    int,
    NativeWorkspaceTextSerialization | None,
]
type NativeWorkspaceDirectoryRead = tuple[str, list[tuple[str, str, int | None]], bool]
type NativeWorkspaceDirectoryTreeLine = tuple[
    int,
    str,
    Literal['file', 'directory', 'symlink', 'omitted'],
    int | None,
]
type NativeWorkspaceDirectoryTreeRead = tuple[
    str,
    list[NativeWorkspaceDirectoryTreeLine],
    int,
    int,
    int,
    int,
    bool,
]
type NativeNamedFileDiscoveryResult = tuple[list[str], Literal['complete', 'file_limit_reached', 'deadline_reached']]
type NativeWorkspaceFileChange = tuple[
    str,
    str,
    str | None,
    str | None,
    str | None,
    NativeWorkspaceObservationReceipt | None,
    int,
    int,
]
type NativeWorkspacePostEditSource = tuple[
    str,
    NativeWorkspaceObservationReceipt,
    list[NativeWorkspaceRenderedLine],
    bool,
]
type NativeWorkspaceEditResult = tuple[
    str,
    int,
    int,
    list[NativeWorkspaceFileChange],
    list[NativeWorkspacePostEditSource],
    bool,
    bool,
    str | None,
    float | None,
]
type NativeHashlineOperation = tuple[
    str,
    int | None,
    str | None,
    int | None,
    str | None,
    list[str],
    str | None,
    str | None,
]
type NativeHashlineSection = tuple[str, str, list[NativeHashlineOperation]]
type NativeWorkspaceObservedSource = tuple[NativeWorkspaceObservationReceipt, list[NativeWorkspaceRenderedLine]]

type NativeAstPosition = tuple[int, int, int]
type NativeAstRange = tuple[NativeAstPosition, NativeAstPosition]
type NativeAstCapture = tuple[str, str, NativeAstRange | None]
type NativeAstMatch = tuple[
    str,
    str,
    str,
    NativeAstRange,
    list[NativeAstCapture],
    list[tuple[int, str]],
]
type NativeAstIssue = tuple[str | None, str | None, str, str]
type NativeAstSearchResult = tuple[list[NativeAstMatch], int, int, int, int, bool, list[NativeAstIssue]]
type NativeAstChange = tuple[str, str, str, str, NativeAstRange]
type NativeAstFileChange = tuple[str, str, str, int]
type NativeAstLanguageInfo = tuple[str, list[str], list[str]]
type NativeGlobMatch = tuple[str, str, int | None, float | None]
type NativeGlobResult = tuple[list[NativeGlobMatch], str, int, int, bool]
type NativeGrepPosition = tuple[int, int, int]
type NativeGrepRange = tuple[NativeGrepPosition, NativeGrepPosition]
type NativeGrepContextLine = tuple[int, str, bool]
type NativeGrepMatch = tuple[
    str,
    NativeGrepRange,
    str,
    bool,
    list[NativeGrepContextLine],
    list[NativeGrepContextLine],
    list[NativeGrepContextLine],
]
type NativeGrepCoverage = tuple[int, int, bool]
type NativeGrepFileMatches = tuple[str, list[NativeGrepMatch], int, bool, bool, NativeGrepCoverage]
type NativeGrepResult = tuple[
    list[NativeGrepFileMatches],
    str,
    bool,
    str,
    int,
    int,
    bool,
    int,
    int,
    int,
    int | None,
    bool,
]
type NativeFffIndexStatus = tuple[str, int, bool, bool, bool]
type NativeFffPathMatch = tuple[str, str, bool, int | None, int | None, str]
type NativeFffFindResult = tuple[list[NativeFffPathMatch], int, int | None, bool]
type NativeFffByteRange = tuple[int, int]
type NativeFffContextLine = tuple[int, str]
type NativeFffGrepMatch = tuple[
    str,
    int,
    int,
    int,
    str,
    list[NativeFffByteRange],
    list[NativeFffContextLine],
    list[NativeFffContextLine],
    bool,
    bool,
    str,
]
type NativeFffGrepResult = tuple[
    list[NativeFffGrepMatch],
    str,
    str | None,
    bool,
    str,
    int,
    int,
    int,
    int,
    int | None,
    bool,
]


class NativeCommandConfigurationError(Exception): ...
class NativeCommandPathError(Exception): ...
class NativeCommandExecutionError(Exception): ...
class NativeCommandCancelledError(Exception): ...
class NativeCommandClosedError(Exception): ...
class NativeCommandJobLimitError(Exception): ...
class NativeCommandJobNotFoundError(Exception): ...


class NativeDiscoveryError(Exception): ...
class NativeDiscoveryConfigurationError(NativeDiscoveryError): ...
class NativeDiscoveryPathError(NativeDiscoveryError): ...
class NativeDiscoveryReadError(NativeDiscoveryError): ...
class NativeDiscoveryEncodingError(NativeDiscoveryReadError): ...
class NativeDiscoveryCancelledError(NativeDiscoveryError): ...
class NativeAstConfigurationError(Exception): ...
class NativeAstPathError(Exception): ...
class NativeAstLanguageError(Exception): ...
class NativeAstPatternError(Exception): ...
class NativeAstLimitError(Exception): ...
class NativeAstProposalStaleError(Exception): ...
class NativeAstWriteError(Exception): ...
class NativeAstCancelledError(Exception): ...
class NativeSearchConfigurationError(Exception): ...
class NativeSearchPathError(Exception): ...
class NativeSearchPatternError(Exception): ...
class NativeSearchLimitError(Exception): ...
class NativeSearchCancelledError(Exception): ...
class NativeSearchReadError(Exception): ...
class NativeFffConfigurationError(Exception): ...
class NativeFffPathError(Exception): ...
class NativeFffQueryError(Exception): ...
class NativeFffPatternError(Exception): ...
class NativeFffLimitError(Exception): ...
class NativeFffIndexNotReadyError(Exception): ...
class NativeFffClosedError(Exception): ...
class NativeFffCancelledError(Exception): ...
class NativeFffRuntimeError(Exception): ...
class NativeFffStartupError(Exception): ...
class NativeWorkspaceReadError(Exception): ...
class NativeWorkspaceEncodingError(NativeWorkspaceReadError): ...
class NativeWorkspaceBinaryFileError(NativeWorkspaceReadError): ...
class NativeWorkspaceLimitError(Exception): ...
class NativeWorkspaceObservationNotFoundError(Exception): ...
class NativeWorkspaceObservationCollisionError(Exception): ...
class NativeWorkspaceUnseenLineError(Exception): ...
class NativeWorkspaceObservedLineChangedError(Exception): ...
class NativeWorkspaceStaleError(Exception): ...
class NativeWorkspaceEditModeError(Exception): ...
class NativeWorkspacePatchError(Exception): ...
class NativeWorkspacePartialCommitError(Exception): ...
class NativeWorkspaceWriteError(Exception): ...
class NativeWorkspacePathError(Exception): ...
class NativeWorkspaceClosedError(Exception): ...
class NativeDocumentsConfigurationError(Exception): ...
class NativeDocumentsPathError(Exception): ...
class NativeDocumentsReadError(Exception): ...
class NativeDocumentsFormatError(Exception): ...
class NativeDocumentsLimitError(Exception): ...
class NativeDocumentsCancelledError(Exception): ...
class NativeDocumentsClosedError(Exception): ...



class NativeCommandCancellation:
    def __new__(cls) -> NativeCommandCancellation: ...
    def cancel(self) -> None: ...


class NativeCommandRequest:
    def __new__(
        cls,
        command: str,
        cwd: str | None,
        env: list[tuple[str, str]],
        timeout_seconds: float,
        max_output_bytes: int,
        max_head_bytes: int,
        cancellation: NativeCommandCancellation,
        owner_tag: str | None,
    ) -> NativeCommandRequest: ...


class NativeCommandJobRequest:
    def __new__(
        cls,
        command: str,
        cwd: str | None,
        env: list[tuple[str, str]],
        timeout_seconds: float | None,
        terminal: tuple[int, int] | None,
        max_buffer_bytes: int,
        owner_tag: str | None,
    ) -> NativeCommandJobRequest: ...


class NativeCommandJobs:
    def __new__(cls, workspace: NativeWorkspace) -> NativeCommandJobs: ...
    def start(self, request: NativeCommandJobRequest) -> NativeCommandJobSnapshot: ...
    def poll(self, job_id: int, offset: int, strip_ansi: bool) -> NativeCommandJobSnapshot: ...
    def write(self, job_id: int, data: str) -> None: ...
    def resize(self, job_id: int, cols: int, rows: int) -> None: ...
    def signal(self, job_id: int, signal: str) -> None: ...
    def wait(
        self,
        job_id: int,
        offset: int,
        strip_ansi: bool,
        timeout_seconds: float,
        cancellation: NativeCommandCancellation,
    ) -> NativeCommandJobSnapshot: ...
    def list_jobs(self) -> list[NativeCommandJobSnapshot]: ...
    def close(self) -> None: ...


class NativeDiscoveryCancellation:
    def __new__(cls) -> NativeDiscoveryCancellation: ...
    def cancel(self) -> None: ...
    def is_cancelled(self) -> bool: ...

class NativeAstCancellation:
    def __new__(cls) -> NativeAstCancellation: ...
    def cancel(self) -> None: ...
class NativeWorkspace:
    def __ovid_capsule__(self) -> CapsuleType: ...
class NativeFilesState: ...
class NativeDocumentsState: ...

class NativeDocumentInspection:
    path: str
    size: int
    sha256: str
    format: str
    mime_type: str | None
    encoding: tuple[str, str] | None
    data: bytes | None

class NativeDocumentBytes:
    path: str
    offset: int
    total_bytes: int
    data: bytes

class NativeDecodedText:
    path: str
    encoding: str
    source: str
    text: str
    truncated: bool
    malformed: bool

class NativeDocumentExtraction:
    path: str
    format: str
    mime_type: str
    total_units: int
    units: list[tuple[int, str | None, str]]
    size: int
    data: bytes | None

class NativeDocumentTable:
    path: str
    format: str
    sheets: list[str]
    sheet: str | None
    encoding: str | None
    header: list[str]
    rows: list[list[str]]
    offset: int
    total_rows: int
    total_columns: int
    columns_truncated: bool

class NativeWorkspaceMutation:
    @property
    def mode(self) -> str: ...
    @property
    def mode_generation(self) -> int: ...
    @property
    def policy_generation(self) -> int: ...
    @property
    def edit_policy_generation(self) -> int: ...

class NativeWorkspaceCancellation:
    def __new__(cls) -> NativeWorkspaceCancellation: ...
    def cancel(self) -> None: ...



class NativeSearchCancellation:
    def __new__(cls) -> NativeSearchCancellation: ...
    def cancel(self) -> None: ...


class NativeFffEngine: ...


class NativeFffCancellation:
    def __new__(cls) -> NativeFffCancellation: ...
    def cancel(self) -> None: ...


class NativeFffConfig:
    def __new__(
        cls,
        watch: bool,
        enable_content_indexing: bool,
        enable_mmap_cache: bool,
        initial_scan_timeout_seconds: float,
        search_timeout_seconds: float,
    ) -> NativeFffConfig: ...


class NativeFffLimits:
    def __new__(
        cls,
        max_results: int,
        max_matches_per_file: int,
        max_patterns: int,
        max_pattern_characters: int,
        max_query_characters: int,
        max_file_bytes: int,
        max_context_lines: int,
        max_search_timeout_seconds: float,
    ) -> NativeFffLimits: ...


class NativeFffFindRequest:
    def __new__(
        cls,
        query: str,
        constraints: tuple[list[str], list[str], str | None],
        kind: str,
        offset: int,
        limit: int,
    ) -> NativeFffFindRequest: ...


class NativeFffGrepRequest:
    def __new__(
        cls,
        query: str,
        constraints: tuple[list[str], list[str], str | None],
        matching: tuple[str, bool],
        pagination: tuple[int, int, int],
        content: tuple[int, int, int, float, bool],
    ) -> NativeFffGrepRequest: ...


class NativeFffMultiGrepRequest:
    def __new__(
        cls,
        patterns: list[str],
        constraints: tuple[list[str], list[str], str | None],
        smart_case: bool,
        pagination: tuple[int, int, int],
        content: tuple[int, int, int, float, bool],
    ) -> NativeFffMultiGrepRequest: ...
class NativeGlobRequest:
    def __new__(
        cls,
        patterns: list[str],
        scan_flags: tuple[bool, bool, list[str]],
        options: tuple[str, str, int, int, float],
        cancellation: NativeSearchCancellation,
    ) -> NativeGlobRequest: ...


class NativeGrepRequest:
    def __new__(
        cls,
        pattern: str,
        scan: tuple[list[str], bool, bool, list[str]],
        matching: tuple[str, bool, bool],
        pagination: tuple[int, int, int],
        content: tuple[int, int, int, str, float],
        limits: tuple[int, int, int, int],
        cancellation: NativeSearchCancellation,
    ) -> NativeGrepRequest: ...


class NativeAstLimits:
    def __new__(
        cls,
        max_matches: int,
        max_files: int,
        max_file_bytes: int,
        max_replacements: int,
        max_changed_files: int,
    ) -> NativeAstLimits: ...


class NativeAstScanOptions:
    def __new__(
        cls,
        paths: list[str],
        include_hidden: bool,
        respect_gitignore: bool,
        exclude_directories: list[str],
    ) -> NativeAstScanOptions: ...


class NativeAstSearchRequest:
    def __new__(
        cls,
        pattern: str,
        scan: NativeAstScanOptions,
        language: str | None,
        strictness: str,
        options: tuple[int, int, bool],
        limits: NativeAstLimits,
        cancellation: NativeAstCancellation,
    ) -> NativeAstSearchRequest: ...


class NativeAstRewriteRequest:
    def __new__(
        cls,
        operations: list[tuple[str, str]],
        scan: NativeAstScanOptions,
        language: str | None,
        strictness: str,
        limits: NativeAstLimits,
        cancellation: NativeAstCancellation,
    ) -> NativeAstRewriteRequest: ...


class NativeAstRewriteComputation:
    def files(self) -> list[tuple[str, str, str, int]]: ...


def runtime_info() -> tuple[str, str, int]: ...
def discovery_find_ancestor_entry(start: str, name: str) -> str | None: ...
def discovery_read_text_files(
    paths: list[str],
    cancellation: NativeDiscoveryCancellation,
) -> list[tuple[str, str]]: ...
def discovery_find_named_files(
    root: str,
    filename: str,
    exclude_directories: list[str],
    limits: tuple[int, int, float],
    cancellation: NativeDiscoveryCancellation,
) -> NativeNamedFileDiscoveryResult: ...
def workspace_create(root: str, state_dir: Path | None = None) -> NativeWorkspace: ...
def workspace_recover(workspace: NativeWorkspace) -> list[tuple[str, list[str], list[str]]]: ...
def workspace_close(workspace: NativeWorkspace) -> None: ...
def workspace_is_closed(workspace: NativeWorkspace) -> bool: ...
def workspace_revision(workspace: NativeWorkspace) -> int: ...
def workspace_policy(workspace: NativeWorkspace) -> NativeWorkspacePolicy: ...
def workspace_set_policy(
    workspace: NativeWorkspace,
    policy: tuple[int, int, int, int],
) -> NativeWorkspacePolicy: ...
def files_create(workspace: NativeWorkspace) -> NativeFilesState: ...
def files_close(files: NativeFilesState) -> None: ...
def files_is_closed(files: NativeFilesState) -> bool: ...
def files_edit_mode(files: NativeFilesState) -> tuple[str, int]: ...
def files_set_edit_mode(files: NativeFilesState, mode: str) -> tuple[str, int]: ...
def files_register_edit_mode(files: NativeFilesState, mode: str) -> None: ...
def files_capture_mutation(files: NativeFilesState, mode: str | None = None) -> NativeWorkspaceMutation: ...
def files_edit_policy(files: NativeFilesState) -> NativeEditPolicy: ...
def files_set_edit_policy(files: NativeFilesState, policy: tuple[bool, float, bool]) -> NativeEditPolicy: ...
def workspace_read_file(
    workspace: NativeWorkspace,
    path: str,
    ranges: list[tuple[int, int | None]],
) -> NativeWorkspaceFileRead: ...
def workspace_list_directory(
    workspace: NativeWorkspace,
    path: str,
    depth: int,
) -> NativeWorkspaceDirectoryRead: ...
def workspace_read_directory_tree(
    workspace: NativeWorkspace,
    path: str,
    depth: int,
    child_limit: int,
) -> NativeWorkspaceDirectoryTreeRead: ...
def workspace_resolve_observation(
    workspace: NativeWorkspace,
    path: str,
    tag: str,
) -> NativeWorkspaceObservationReceipt: ...
def workspace_validate_observed_lines(
    workspace: NativeWorkspace,
    path: str,
    tag: str,
    lines: list[int],
) -> NativeWorkspaceObservationReceipt: ...
def workspace_observe_source_lines(
    workspace: NativeWorkspace,
    path: str,
    claims: list[tuple[int, str]],
    spans: list[tuple[int, int, int, int]],
    complete_presentation: bool,
) -> NativeWorkspaceObservedSource: ...
def workspace_rehydrate_observation(
    workspace: NativeWorkspace,
    path: str,
    content_sha256: str,
    line_numbers: list[int],
    complete_presentation: bool,
) -> Literal['restored', 'stale', 'skipped']: ...
def files_create_file(
    files: NativeFilesState,
    path: str,
    content: str,
    create_parents: bool,
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def files_replace_file(
    files: NativeFilesState,
    path: str,
    content: str,
    expected_observation: str,
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def files_replace_text(
    files: NativeFilesState,
    mutation: NativeWorkspaceMutation,
    path: str,
    replacement: tuple[str, str, bool],
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def files_patch(
    files: NativeFilesState,
    mutation: NativeWorkspaceMutation,
    path: str,
    edits: list[tuple[str, str | None, str | None]],
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def files_apply_patch(
    files: NativeFilesState,
    mutation: NativeWorkspaceMutation,
    input: str,
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def files_hashline(
    files: NativeFilesState,
    mutation: NativeWorkspaceMutation,
    sections: list[NativeHashlineSection],
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def files_delete_file(
    files: NativeFilesState,
    path: str,
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def files_move_file(
    files: NativeFilesState,
    path: str,
    destination: str,
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def documents_create(
    workspace: NativeWorkspace,
    limits: tuple[int, int, int, int, int, int],
) -> NativeDocumentsState: ...
def documents_inspect(
    documents: NativeDocumentsState,
    path: str,
    max_data_bytes: int,
    cancellation: NativeWorkspaceCancellation,
) -> NativeDocumentInspection: ...
def documents_read_bytes(
    documents: NativeDocumentsState,
    path: str,
    window: tuple[int, int],
    cancellation: NativeWorkspaceCancellation,
) -> NativeDocumentBytes: ...
def documents_decode_text(
    documents: NativeDocumentsState,
    path: str,
    encoding: str | None,
    cancellation: NativeWorkspaceCancellation,
) -> NativeDecodedText: ...
def documents_extract(
    documents: NativeDocumentsState,
    path: str,
    window: tuple[int, int],
    max_data_bytes: int,
    cancellation: NativeWorkspaceCancellation,
) -> NativeDocumentExtraction: ...
def documents_read_table(
    documents: NativeDocumentsState,
    path: str,
    sheet: str | None,
    window: tuple[int, int],
    cancellation: NativeWorkspaceCancellation,
) -> NativeDocumentTable: ...
def command_execute(workspace: NativeWorkspace, request: NativeCommandRequest) -> NativeCommandResult: ...
def command_reap_orphans(workspace: NativeWorkspace) -> NativeCommandReapReport: ...
def search_glob(workspace: NativeWorkspace, request: NativeGlobRequest) -> NativeGlobResult: ...
def search_grep(workspace: NativeWorkspace, request: NativeGrepRequest) -> NativeGrepResult: ...
def fff_create(workspace: NativeWorkspace, config: NativeFffConfig, limits: NativeFffLimits) -> NativeFffEngine: ...
def fff_start(engine: NativeFffEngine) -> NativeFffIndexStatus: ...
def fff_wait_ready(engine: NativeFffEngine, timeout_seconds: float) -> NativeFffIndexStatus: ...
def fff_status(engine: NativeFffEngine) -> NativeFffIndexStatus: ...
def fff_rescan(engine: NativeFffEngine) -> NativeFffIndexStatus: ...
def fff_update_paths(engine: NativeFffEngine, changes: list[tuple[str, bool]]) -> bool: ...
def fff_close(engine: NativeFffEngine) -> None: ...
def fff_find(engine: NativeFffEngine, request: NativeFffFindRequest) -> NativeFffFindResult: ...
def fff_grep(
    engine: NativeFffEngine,
    request: NativeFffGrepRequest,
    cancellation: NativeFffCancellation,
) -> NativeFffGrepResult: ...
def fff_multi_grep(
    engine: NativeFffEngine,
    request: NativeFffMultiGrepRequest,
    cancellation: NativeFffCancellation,
) -> NativeFffGrepResult: ...
def fff_version() -> str: ...
def ast_supported_languages() -> list[NativeAstLanguageInfo]: ...
def ast_grep_version() -> str: ...
def ast_search(workspace: NativeWorkspace, request: NativeAstSearchRequest) -> NativeAstSearchResult: ...
def ast_preview_rewrite(
    workspace: NativeWorkspace,
    request: NativeAstRewriteRequest,
) -> tuple[
    NativeAstRewriteComputation,
    list[NativeAstChange],
    list[NativeAstFileChange],
    int,
    int,
    list[NativeAstIssue],
]: ...
def ast_apply_rewrite(
    workspace: NativeWorkspace,
    computation: NativeAstRewriteComputation,
    cancellation: NativeAstCancellation,
) -> tuple[list[NativeAstFileChange], int]: ...
