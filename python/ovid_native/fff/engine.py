import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Self

from ovid_native import _native
from ovid_native.execution import run_native_translated
from ovid_native.fff import _mapping
from ovid_native.fff._changes import FffChangeQueue
from ovid_native.fff.errors import _ERROR_TRANSLATOR, FffConfigurationError
from ovid_native.fff.models import (
    FffConfig,
    FffConstraints,
    FffFindRequest,
    FffFindResult,
    FffGrepRequest,
    FffGrepResult,
    FffIndexStatus,
    FffLimits,
    FffMultiGrepRequest,
)
from ovid_native.workspace._native_workspace import create_native_workspace, ensure_workspace_open
from ovid_native.workspace.events import WorkspaceChangeEvents


class FffEngine:
    def __init__(
        self,
        *,
        root: Path,
        config: FffConfig = FffConfig(),
        limits: FffLimits = FffLimits(),
    ) -> None:
        workspace = create_native_workspace(root, error=FffConfigurationError)

        self._initialize(workspace, config=config, limits=limits, change_events=None)

    @classmethod
    def _create_from_workspace(
        cls,
        workspace: _native.NativeWorkspace,
        *,
        config: FffConfig = FffConfig(),
        limits: FffLimits = FffLimits(),
        change_events: WorkspaceChangeEvents | None = None,
    ) -> Self:
        engine = cls.__new__(cls)
        engine._initialize(workspace, config=config, limits=limits, change_events=change_events)
        return engine

    def _initialize(
        self,
        workspace: _native.NativeWorkspace,
        *,
        config: FffConfig,
        limits: FffLimits,
        change_events: WorkspaceChangeEvents | None,
    ) -> None:
        self._workspace = workspace
        self._config = config
        self._refresh = config.refresh if config.watch else 'rescan'
        self._indexed_revision: int | None = None
        native_config = _native.NativeFffConfig(
            config.watch,
            config.enable_content_indexing,
            config.enable_mmap_cache,
            config.initial_scan_timeout_seconds,
            config.search_timeout_seconds,
        )
        native_limits = _native.NativeFffLimits(
            limits.max_results,
            limits.max_matches_per_file,
            limits.max_patterns,
            limits.max_pattern_characters,
            limits.max_query_characters,
            limits.max_file_bytes,
            limits.max_context_lines,
            limits.max_search_timeout_seconds,
        )
        try:
            self._native = _native.create_fff_engine(workspace, native_config, native_limits)
        except _ERROR_TRANSLATOR.native_errors as error:
            raise _ERROR_TRANSLATOR(error) from error
        self._changes = FffChangeQueue()
        self._subscription = (
            change_events.subscribe(self._changes.record)
            if change_events is not None and self._refresh == 'watch'
            else None
        )

    async def start(self) -> FffIndexStatus:
        ensure_workspace_open(self._workspace)
        return _mapping.convert_index_status(await self._run(lambda: _native.start_fff(self._native)))

    async def wait_ready(self, *, timeout_seconds: float | None = None) -> FffIndexStatus:
        ensure_workspace_open(self._workspace)
        timeout = timeout_seconds if timeout_seconds is not None else self._config.initial_scan_timeout_seconds
        value = await self._run(lambda: _native.wait_fff_ready(self._native, timeout))
        self._indexed_revision = _native.get_workspace_revision(self._workspace)
        return _mapping.convert_index_status(value)

    async def get_status(self) -> FffIndexStatus:
        ensure_workspace_open(self._workspace)
        return _mapping.convert_index_status(await self._run(lambda: _native.get_fff_status(self._native)))

    async def rescan(self) -> FffIndexStatus:
        ensure_workspace_open(self._workspace)
        return _mapping.convert_index_status(await self._run(lambda: _native.rescan_fff_index(self._native)))

    async def close(self) -> None:
        if self._subscription is not None:
            self._subscription.close()
        await self._run(lambda: _native.close_fff_engine(self._native))

    async def find(self, request: FffFindRequest) -> FffFindResult:
        await self._refresh_if_stale()
        constraints = self._convert_constraints(request.constraints)
        native_request = _native.NativeFffFindRequest(
            request.query,
            constraints,
            request.kind,
            request.offset,
            request.limit,
        )
        value = await self._search(lambda: _native.find_fff_paths(self._native, native_request))
        return _mapping.convert_find_result(value)

    async def grep(self, request: FffGrepRequest) -> FffGrepResult:
        await self._refresh_if_stale()
        cancellation = _native.NativeFffCancellation()
        native_request = _native.NativeFffGrepRequest(
            request.query,
            self._convert_constraints(request.constraints),
            (request.mode, request.smart_case),
            *self._build_grep_options(request),
        )
        value = await self._search(
            lambda: _native.grep_fff(self._native, native_request, cancellation), cancellation=cancellation
        )
        return _mapping.convert_grep_result(value)

    async def grep_multiple(self, request: FffMultiGrepRequest) -> FffGrepResult:
        await self._refresh_if_stale()
        cancellation = _native.NativeFffCancellation()
        native_request = _native.NativeFffMultiGrepRequest(
            list(request.patterns),
            self._convert_constraints(request.constraints),
            request.smart_case,
            *self._build_grep_options(request),
        )
        value = await self._search(
            lambda: _native.grep_fff_multiple(self._native, native_request, cancellation), cancellation=cancellation
        )
        return _mapping.convert_grep_result(value)

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    @staticmethod
    def _convert_constraints(value: FffConstraints) -> tuple[list[str], list[str], str | None]:
        return list(value.include), list(value.exclude), value.git_status

    @staticmethod
    def _build_grep_options(
        request: FffGrepRequest | FffMultiGrepRequest,
    ) -> tuple[tuple[int, int, int], tuple[int, int, int, float, bool]]:
        return (
            (request.file_offset, request.limit, request.matches_per_file),
            (
                request.context_before,
                request.context_after,
                request.max_file_bytes,
                request.timeout_seconds,
                request.classify_definitions,
            ),
        )

    async def _search[Native](
        self, operation: Callable[[], Native], *, cancellation: _native.NativeFffCancellation | None = None
    ) -> Native:
        value = await self._run(operation, cancellation=cancellation)
        self._indexed_revision = _native.get_workspace_revision(self._workspace)
        return value

    async def _refresh_if_stale(self) -> None:
        ensure_workspace_open(self._workspace)
        revision = _native.get_workspace_revision(self._workspace)
        pending = self._changes.take()
        if self._indexed_revision is None:
            return
        if self._refresh == 'rescan':
            if self._indexed_revision != revision:
                await self._rescan_and_wait()
            return

        settle_from = pending.settle_from
        if revision > max(self._indexed_revision, pending.reported_revision):
            settle_from = time.monotonic()
        if pending.paths and not await self._run(lambda: _native.update_fff_paths(self._native, pending.paths)):
            await self._rescan_and_wait()
        if settle_from is not None:
            await self._settle(settle_from)

    async def _rescan_and_wait(self) -> None:
        await self._run(lambda: _native.rescan_fff_index(self._native))
        await self.wait_ready()

    async def _settle(self, settle_from: float) -> None:
        budget = self._config.search_timeout_seconds
        delay = min(max(settle_from + self._config.command_settle_seconds - time.monotonic(), 0.0), budget)
        await asyncio.sleep(delay)
        await self.wait_ready(timeout_seconds=budget - delay)

    async def _run[Native](
        self, operation: Callable[[], Native], *, cancellation: _native.NativeFffCancellation | None = None
    ) -> Native:
        return await run_native_translated(operation, translator=_ERROR_TRANSLATOR, cancellation=cancellation)
