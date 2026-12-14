from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Self

from ovid_native import _native
from ovid_native.execution import NativeErrorTranslator, run_native_translated
from ovid_native.search import _mapping
from ovid_native.search.errors import (
    SearchCancelledError,
    SearchConfigurationError,
    SearchLimitError,
    SearchPathError,
    SearchPatternError,
    SearchReadError,
)
from ovid_native.search.models import GlobRequest, GlobResult, GrepRequest, GrepResult, SearchLimits
from ovid_native.workspace._native_workspace import create_native_workspace
from ovid_native.workspace.errors import WorkspaceClosedError


_ERROR_TRANSLATOR = NativeErrorTranslator(
    {
        _native.NativeSearchConfigurationError: SearchConfigurationError,
        _native.NativeSearchPathError: SearchPathError,
        _native.NativeSearchPatternError: SearchPatternError,
        _native.NativeSearchLimitError: SearchLimitError,
        _native.NativeSearchCancelledError: SearchCancelledError,
        _native.NativeSearchReadError: SearchReadError,
    }
)


class SearchEngine:
    def __init__(self, *, root: Path, limits: SearchLimits | None = None) -> None:
        workspace = create_native_workspace(root, error=SearchConfigurationError)

        self._workspace = workspace
        self._limits = limits if limits is not None else SearchLimits()

    @classmethod
    def _create_from_workspace(
        cls,
        workspace: _native.NativeWorkspace,
        *,
        limits: SearchLimits | None = None,
    ) -> Self:
        engine = cls.__new__(cls)
        engine._workspace = workspace
        engine._limits = limits if limits is not None else SearchLimits()
        return engine

    async def glob(self, request: GlobRequest) -> GlobResult:
        self._ensure_open()
        _validate_glob_limits(request, self._limits)
        cancellation = _native.NativeSearchCancellation()
        native_request = _native.NativeGlobRequest(
            list(request.patterns),
            (request.include_hidden, request.respect_gitignore, list(request.exclude_directories)),
            (
                request.file_type,
                request.order,
                request.limit,
                self._limits.max_scan_files,
                request.timeout_seconds,
            ),
            cancellation,
        )
        result = await run_native_translated(
            lambda: _native.search_glob(self._workspace, native_request),
            cancellation=cancellation,
            translator=_ERROR_TRANSLATOR,
        )
        return _mapping.convert_glob_result(result)

    async def grep(self, request: GrepRequest) -> GrepResult:
        self._ensure_open()
        return await _run_grep(
            request,
            self._limits,
            lambda native_request: _native.search_grep(self._workspace, native_request),
        )

    def _ensure_open(self) -> None:
        if _native.is_workspace_closed(self._workspace):
            raise WorkspaceClosedError('Workspace session is closed')


async def grep_artifacts(files: Mapping[str, Path], request: GrepRequest) -> GrepResult:
    """The file-byte limit covers the largest artifact of 1 GiB, so the search reads each artifact in full."""
    limits = SearchLimits(max_file_bytes=1_073_741_824)
    native_files = [(str(path), address) for address, path in files.items()]
    return await _run_grep(
        request.model_copy(update={'max_file_bytes': limits.max_file_bytes}),
        limits,
        lambda native_request: _native.search_grep_files(native_files, native_request),
    )


async def _run_grep(
    request: GrepRequest,
    limits: SearchLimits,
    search: Callable[[_native.NativeGrepRequest], _native.NativeGrepResult],
) -> GrepResult:
    _validate_grep_limits(request, limits)
    cancellation = _native.NativeSearchCancellation()
    native_request = _native.NativeGrepRequest(
        request.pattern,
        (
            list(request.scan.paths),
            request.scan.include_hidden,
            request.scan.respect_gitignore,
            list(request.scan.exclude_directories),
        ),
        (request.mode, request.case_sensitive, request.multiline),
        (request.file_offset, request.file_limit, request.matches_per_file),
        (
            request.context_before,
            request.context_after,
            request.max_file_bytes,
            request.large_file_mode,
            request.timeout_seconds,
        ),
        (
            limits.max_scan_files,
            limits.max_grep_matches,
            limits.max_matches_per_file,
            limits.max_line_characters,
        ),
        cancellation,
    )
    result = await run_native_translated(
        lambda: search(native_request),
        cancellation=cancellation,
        translator=_ERROR_TRANSLATOR,
    )
    return _mapping.convert_grep_result(result)


def _validate_glob_limits(request: GlobRequest, limits: SearchLimits) -> None:
    if request.limit > limits.max_glob_results:
        raise SearchLimitError(f'Glob limit exceeds the engine ceiling of {limits.max_glob_results}')
    if request.timeout_seconds > limits.max_timeout_seconds:
        raise SearchLimitError(f'Glob timeout exceeds the engine ceiling of {limits.max_timeout_seconds} seconds')


def _validate_grep_limits(request: GrepRequest, limits: SearchLimits) -> None:
    checks = (
        (request.file_limit, limits.max_grep_files, 'file limit'),
        (request.matches_per_file, limits.max_matches_per_file, 'matches-per-file limit'),
        (request.max_file_bytes, limits.max_file_bytes, 'file-byte limit'),
        (request.context_before, limits.max_context_lines, 'before-context limit'),
        (request.context_after, limits.max_context_lines, 'after-context limit'),
        (request.timeout_seconds, limits.max_timeout_seconds, 'timeout'),
    )
    for value, ceiling, name in checks:
        if value > ceiling:
            raise SearchLimitError(f'Grep {name} exceeds the engine ceiling of {ceiling}')
