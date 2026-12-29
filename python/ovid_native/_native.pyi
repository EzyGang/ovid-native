from collections.abc import Sequence
from pathlib import Path
from types import CapsuleType
from typing import Literal

type NativeCommandResult = tuple[str, str, int, int | None, bool, int, int, int, int, str | None, bool]
type NativeCommandReapReport = tuple[list[tuple[int, str | None, str]], int]
type NativeCommandJobSnapshot = tuple[
    int, Literal['running', 'exited', 'failed', 'timed_out', 'killed'], int | None, str, str, int, int, int, int
]
type NativeShellWord = tuple[str, Literal['none', 'pattern', 'value', 'other']]
type NativeFileRedirects = list[
    tuple[Literal['<', '>', '>>', '<>', '>|', '<&', '>&', '&>', '&>>'], NativeShellWord]
]
type NativeRedirects = tuple[NativeFileRedirects, list[NativeShellWord]]
type NativeParsedCommand = tuple[
    list[tuple[list[NativeShellWord], list[NativeShellWord], NativeRedirects]],
    list[
        tuple[
            Literal[
                'arithmetic',
                'case',
                'coprocess',
                'for',
                'function',
                'group',
                'if',
                'subshell',
                'test',
                'until',
                'while',
            ],
            NativeRedirects,
        ]
    ],
    list[str],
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
type NativeWorkspaceFileDiff = tuple[int, int, list[tuple[Literal['removed', 'added'], int, str]]]
type NativeWorkspaceFileChange = tuple[
    str,
    str,
    str | None,
    str | None,
    str | None,
    NativeWorkspaceObservationReceipt | None,
    int,
    int,
    NativeWorkspaceFileDiff | None,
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
    Sequence[str],
    str | None,
    str | None,
]
type NativeHashlineSection = tuple[str, str, Sequence[NativeHashlineOperation]]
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
class NativeCommandSyntaxError(Exception): ...
class NativeCommandParseLimitError(Exception): ...


class NativeDiscoveryError(Exception): ...
class NativeDiscoveryConfigurationError(NativeDiscoveryError): ...
class NativeDiscoveryPathError(NativeDiscoveryError): ...
class NativeDiscoveryReadError(NativeDiscoveryError): ...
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
class NativeWorkspaceHashlineRejectedError(Exception): ...
class NativeWorkspaceWriteError(Exception): ...
class NativeWorkspacePathError(Exception): ...
class NativeWorkspaceClosedError(Exception): ...



class NativeCommandCancellation:
    def __new__(cls) -> NativeCommandCancellation: ...
    def cancel(self) -> None: ...


class NativeCommandRequest:
    def __new__(
        cls,
        command: str,
        cwd: str | None,
        env: list[tuple[str, str]],
        env_remove: tuple[str, ...],
        timeout_seconds: float,
        max_output_bytes: int,
        max_head_bytes: int,
        cancellation: NativeCommandCancellation,
        owner_tag: str | None,
        artifact_path: str | None,
        max_artifact_bytes: int,
    ) -> NativeCommandRequest: ...


class NativeCommandJobRequest:
    def __new__(
        cls,
        command: str,
        cwd: str | None,
        env: list[tuple[str, str]],
        env_remove: tuple[str, ...],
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
    def list_files(self) -> list[tuple[str, str, str, int]]: ...


def get_runtime_info() -> tuple[str, str, int]: ...
def find_discovery_ancestor_entry(start: str, name: str) -> str | None: ...
def read_discovery_text_files(
    paths: list[str],
    max_bytes: int,
    cancellation: NativeDiscoveryCancellation,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]: ...
def find_discovery_named_files(
    root: str,
    filename: str,
    exclude_directories: list[str],
    limits: tuple[int, int, float],
    cancellation: NativeDiscoveryCancellation,
) -> NativeNamedFileDiscoveryResult: ...
def create_workspace(root: str, state_dir: Path | None = None) -> NativeWorkspace: ...
def recover_workspace(workspace: NativeWorkspace) -> list[tuple[str, list[str], list[str]]]: ...
def close_workspace(workspace: NativeWorkspace) -> None: ...
def is_workspace_closed(workspace: NativeWorkspace) -> bool: ...
def get_workspace_revision(workspace: NativeWorkspace) -> int: ...
def mark_workspace_changed(workspace: NativeWorkspace) -> int: ...
def get_workspace_policy(workspace: NativeWorkspace) -> NativeWorkspacePolicy: ...
def set_workspace_policy(
    workspace: NativeWorkspace,
    policy: tuple[int, int, int, int],
) -> NativeWorkspacePolicy: ...
def create_files_state(workspace: NativeWorkspace) -> NativeFilesState: ...
def close_files_state(files: NativeFilesState) -> None: ...
def is_files_state_closed(files: NativeFilesState) -> bool: ...
def get_files_edit_mode(files: NativeFilesState) -> tuple[str, int]: ...
def set_files_edit_mode(files: NativeFilesState, mode: str) -> tuple[str, int]: ...
def register_files_edit_mode(files: NativeFilesState, mode: str) -> None: ...
def capture_files_mutation(files: NativeFilesState, mode: str | None = None) -> NativeWorkspaceMutation: ...
def get_files_edit_policy(files: NativeFilesState) -> NativeEditPolicy: ...
def set_files_edit_policy(files: NativeFilesState, policy: tuple[bool, float, bool]) -> NativeEditPolicy: ...
def read_workspace_file(
    workspace: NativeWorkspace,
    path: str,
    ranges: list[tuple[int, int | None]],
    max_rendered: int | None,
) -> NativeWorkspaceFileRead: ...
def read_workspace_bytes(
    workspace: NativeWorkspace,
    path: str,
    max_bytes: int,
    prefix: bool,
) -> tuple[str, bytes, int]: ...
def list_workspace_directory(
    workspace: NativeWorkspace,
    path: str,
    depth: int,
) -> NativeWorkspaceDirectoryRead: ...
def read_workspace_directory_tree(
    workspace: NativeWorkspace,
    path: str,
    depth: int,
    child_limit: int,
) -> NativeWorkspaceDirectoryTreeRead: ...
def resolve_workspace_observation(
    workspace: NativeWorkspace,
    path: str,
    tag: str,
) -> NativeWorkspaceObservationReceipt: ...
def validate_workspace_observed_lines(
    workspace: NativeWorkspace,
    path: str,
    tag: str,
    lines: list[int],
) -> NativeWorkspaceObservationReceipt: ...
def observe_workspace_source_lines(
    workspace: NativeWorkspace,
    path: str,
    claims: list[tuple[int, str]],
    spans: list[tuple[int, int, int, int]],
    complete_presentation: bool,
) -> NativeWorkspaceObservedSource: ...
def rehydrate_workspace_observation(
    workspace: NativeWorkspace,
    path: str,
    content_sha256: str,
    line_numbers: list[int],
    complete_presentation: bool,
) -> Literal['restored', 'stale', 'skipped']: ...
def write_workspace_file(
    files: NativeFilesState,
    path: str,
    content: str,
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def replace_workspace_text(
    files: NativeFilesState,
    mutation: NativeWorkspaceMutation,
    path: str,
    replacement: tuple[str, str, bool],
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def patch_workspace_file(
    files: NativeFilesState,
    mutation: NativeWorkspaceMutation,
    path: str,
    edits: list[tuple[str, str | None, str | None]],
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def apply_workspace_patch(
    files: NativeFilesState,
    mutation: NativeWorkspaceMutation,
    input: str,
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def list_workspace_patch_paths(input: str) -> list[str]: ...
def apply_workspace_hashline(
    files: NativeFilesState,
    mutation: NativeWorkspaceMutation,
    sections: Sequence[NativeHashlineSection],
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def delete_workspace_file(
    files: NativeFilesState,
    path: str,
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def move_workspace_file(
    files: NativeFilesState,
    path: str,
    destination: str,
    cancellation: NativeWorkspaceCancellation,
) -> NativeWorkspaceEditResult: ...
def execute_command(workspace: NativeWorkspace, request: NativeCommandRequest) -> NativeCommandResult: ...
def reap_command_orphans(workspace: NativeWorkspace) -> NativeCommandReapReport: ...
def parse_command_text(command: str) -> NativeParsedCommand: ...
def search_glob(workspace: NativeWorkspace, request: NativeGlobRequest) -> NativeGlobResult: ...
def search_grep(workspace: NativeWorkspace, request: NativeGrepRequest) -> NativeGrepResult: ...
def search_grep_files(files: list[tuple[str, str]], request: NativeGrepRequest) -> NativeGrepResult: ...
def create_fff_engine(workspace: NativeWorkspace, config: NativeFffConfig, limits: NativeFffLimits) -> NativeFffEngine: ...
def start_fff(engine: NativeFffEngine) -> NativeFffIndexStatus: ...
def wait_fff_ready(engine: NativeFffEngine, timeout_seconds: float) -> NativeFffIndexStatus: ...
def get_fff_status(engine: NativeFffEngine) -> NativeFffIndexStatus: ...
def rescan_fff_index(engine: NativeFffEngine) -> NativeFffIndexStatus: ...
def update_fff_paths(engine: NativeFffEngine, changes: list[tuple[str, bool]]) -> bool: ...
def close_fff_engine(engine: NativeFffEngine) -> None: ...
def find_fff_paths(engine: NativeFffEngine, request: NativeFffFindRequest) -> NativeFffFindResult: ...
def grep_fff(
    engine: NativeFffEngine,
    request: NativeFffGrepRequest,
    cancellation: NativeFffCancellation,
) -> NativeFffGrepResult: ...
def grep_fff_multiple(
    engine: NativeFffEngine,
    request: NativeFffMultiGrepRequest,
    cancellation: NativeFffCancellation,
) -> NativeFffGrepResult: ...
def get_fff_version() -> str: ...
def list_ast_supported_languages() -> list[NativeAstLanguageInfo]: ...
def get_ast_grep_version() -> str: ...
def search_ast(workspace: NativeWorkspace, request: NativeAstSearchRequest) -> NativeAstSearchResult: ...
def preview_ast_rewrite(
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
def apply_ast_rewrite(
    workspace: NativeWorkspace,
    computation: NativeAstRewriteComputation,
    cancellation: NativeAstCancellation,
) -> tuple[list[NativeAstFileChange], int]: ...
