from typing import Any, cast

from ovid_core.errors import ToolExecutionError
from ovid_core.read import Resource, ResourceLimits, ResourceReadError, ResourceRequest, ResourceSource, ResourceSpec
from ovid_core.tools.access import CallAccess
from ovid_core.tools.base import ToolExecutionContext
from pydantic import JsonValue

from ovid_native.files.byte_reads import WorkspaceBytesReadRequest
from ovid_native.files.edit_modes import EditModeState
from ovid_native.files.models import ReadLineRange, WorkspaceDirectoryTreeReadRequest, WorkspaceFileReadRequest
from ovid_native.files.read_results import (
    RenderedReadTarget,
    render_directory_read,
    render_file_read,
    render_read_error,
)
from ovid_native.files.read_targets import (
    MAX_READ_LINES,
    PlannedReadTarget,
    list_read_paths,
    parse_read_target,
    plan_read_target,
    split_read_targets,
)
from ovid_native.files.tool_metadata import WorkspaceFilesToolMetadata
from ovid_native.workspace.access import describe_paths
from ovid_native.workspace.errors import WorkspaceError, WorkspaceLimitError, WorkspacePathError, WorkspaceReadError
from ovid_native.workspace.evidence import WorkspaceSourcePresentation, capture_source_presentation
from ovid_native.workspace.models import WorkspaceFilesProvider


class WorkspaceFileSchemeHandler:
    """Serve plain paths and `file://` URLs from the workspace to the Ovid Core `read` tool.

    The handler parses the native selectors itself. `:N` reads from line `N`, and `;` separates several targets.
    A text or directory read is a complete presentation within `limits.output_chars`, and it names its continuation.
    A text read records an observation receipt for the returned lines only. A format read records no receipt.
    """

    id: str = 'ovid_native.files'
    scheme: str = 'file'
    spec: ResourceSpec = ResourceSpec(backing='file', selectors='opaque', immutable=False)

    def __init__(self, *, provider: WorkspaceFilesProvider, state: EditModeState) -> None:
        self._provider = provider
        self._state = state

    def get_prompt_doc(self) -> str | None:
        return None

    def describe_access(self, url: str) -> CallAccess:
        return describe_paths(list_read_paths(url), 'read')

    async def resolve(
        self, url: str, request: ResourceRequest, limits: ResourceLimits, context: ToolExecutionContext[Any]
    ) -> Resource:
        selection = self._state.current
        presentation = capture_source_presentation(selection.mode, selection.generation)
        ranges: tuple[ReadLineRange, ...] = ()
        if request.offset is not None or request.limit is not None:
            start = request.offset or 1
            ranges = (ReadLineRange(start=start, end=None if request.limit is None else start + request.limit - 1),)

        if context.script_call:
            return await self._read_script_text(url, ranges, presentation, limits.output_chars)

        content, metadata = await self._read(url, ranges, presentation, limits.output_chars)
        if metadata.get('status') == 'error':
            raise ToolExecutionError(content)

        offset, total = _get_read_window(metadata)
        return Resource(
            text=content,
            metadata=cast('dict[str, JsonValue]', metadata),
            offset=offset,
            total=total,
            truncated=metadata.get('truncated') is True,
            framed=False,
        )

    async def open_source(self, url: str, limits: ResourceLimits, context: ToolExecutionContext[Any]) -> ResourceSource:
        del context
        try:
            file = await self._provider.read_bytes(WorkspaceBytesReadRequest(path=url, max_bytes=0, prefix=True))
        except WorkspacePathError as error:
            return ResourceSource(name=url, size=0, data=_MissingFile(ResourceReadError('not_found', str(error))))

        stream = _WorkspaceFileStream(provider=self._provider, path=file.path, max_bytes=limits.input_bytes)
        return ResourceSource(name=file.path, size=file.size, data=stream)

    async def _read_script_text(
        self,
        url: str,
        ranges: tuple[ReadLineRange, ...],
        presentation: WorkspaceSourcePresentation,
        chars: int,
    ) -> Resource:
        """Return the plain line text of one file, because a script needs the text without Hashline tags."""
        try:
            target = plan_read_target(parse_read_target(url, ranges), MAX_READ_LINES)
            request = WorkspaceFileReadRequest(path=target.path, ranges=target.ranges, max_rendered_bytes=chars)
            result = await self._provider.read_file(request)
        except WorkspaceError as error:
            raise ResourceReadError(
                'not_found' if isinstance(error, WorkspacePathError) else 'unsupported', str(error)
            ) from error

        rendered = render_file_read(result, presentation, target)
        return Resource(
            text='\n'.join(line.text for line in result.lines),
            offset=result.lines[0].line_number if result.lines else 1,
            total=result.total_lines,
            truncated=rendered.metadata.get('truncated') is True,
            tag=None if result.observation is None else result.observation.tag,
        )

    async def _read(
        self,
        argument: str,
        ranges: tuple[ReadLineRange, ...],
        presentation: WorkspaceSourcePresentation,
        chars: int,
    ) -> tuple[str, WorkspaceFilesToolMetadata]:
        try:
            raw_targets = (argument,)
            if ';' in argument:
                # A file name can contain `;`, so the complete argument is one target when it parses and names a path.
                try:
                    literal = plan_read_target(parse_read_target(argument, ranges), MAX_READ_LINES)
                except WorkspaceReadError:
                    raw_targets = split_read_targets(argument)
                else:
                    try:
                        return _combine_targets((await self._read_target(literal, presentation, chars),))
                    except WorkspacePathError:
                        raw_targets = split_read_targets(argument)
        except WorkspaceError as error:
            return _combine_targets((render_read_error(argument, error),))

        line_budget = max(1, MAX_READ_LINES // len(raw_targets))
        # Each target keeps 32 characters for its separator and its share of the failure footer.
        target_chars = chars // len(raw_targets) - 32
        rendered_targets: list[RenderedReadTarget] = []
        for raw_target in raw_targets:
            try:
                target = plan_read_target(parse_read_target(raw_target, ranges), line_budget)
                rendered_targets.append(await self._read_target(target, presentation, target_chars))
            except WorkspaceError as error:
                rendered_targets.append(render_read_error(raw_target, error))

        return _combine_targets(tuple(rendered_targets))

    async def _read_target(
        self,
        target: PlannedReadTarget,
        presentation: WorkspaceSourcePresentation,
        chars: int,
    ) -> RenderedReadTarget:
        # The lines leave room for the `[path#TAG]` header and the notices, which name the path and the ranges.
        budget = max(0, chars - 3 * len(target.path) - 1200)
        request = WorkspaceFileReadRequest(path=target.path, ranges=target.ranges, max_rendered_bytes=budget)
        try:
            result = await self._provider.read_file(request)
        except WorkspacePathError as file_error:
            try:
                directory = await self._provider.read_directory_tree(
                    WorkspaceDirectoryTreeReadRequest(path=target.path)
                )
            except WorkspacePathError:
                raise file_error from None

            return render_directory_read(directory, target, budget)

        return render_file_read(result, presentation, target)


class _WorkspaceFileStream:
    def __init__(self, *, provider: WorkspaceFilesProvider, path: str, max_bytes: int) -> None:
        self._provider = provider
        self._path = path
        self._max_bytes = max_bytes

    async def read_head(self, size: int) -> bytes:
        return await self._read_bytes(WorkspaceBytesReadRequest(path=self._path, max_bytes=size, prefix=True))

    async def read(self) -> bytes:
        return await self._read_bytes(WorkspaceBytesReadRequest(path=self._path, max_bytes=self._max_bytes))

    async def _read_bytes(self, request: WorkspaceBytesReadRequest) -> bytes:
        try:
            result = await self._provider.read_bytes(request)
        except WorkspaceLimitError as error:
            raise ResourceReadError('too_large', str(error)) from error
        except WorkspacePathError as error:
            raise ResourceReadError('not_found', str(error)) from error

        return result.data


class _MissingFile:
    """Give no head bytes, so the router reads the path as text, and fail a format read with `error`."""

    def __init__(self, error: ResourceReadError) -> None:
        self._error = error

    async def read_head(self, size: int) -> bytes:
        del size
        return b''

    async def read(self) -> bytes:
        raise self._error


def _combine_targets(targets: tuple[RenderedReadTarget, ...]) -> tuple[str, WorkspaceFilesToolMetadata]:
    if len(targets) == 1:
        return targets[0].content, targets[0].metadata

    successful = sum(target.metadata['status'] == 'ok' for target in targets)
    metadata: WorkspaceFilesToolMetadata = {
        'kind': 'multi',
        'target_count': len(targets),
        'successful_targets': successful,
        'failed_targets': len(targets) - successful,
        'truncated': any(target.metadata.get('truncated') is True for target in targets),
        'targets': [target.metadata for target in targets],
        'observations': [observation for target in targets for observation in target.metadata.get('observations', [])],
    }
    sections = [target.content for target in targets]
    if successful < len(targets):
        sections.append(f'[{len(targets) - successful} of {len(targets)} targets failed]')
    return '\n\n'.join(sections), metadata


def _get_read_window(metadata: WorkspaceFilesToolMetadata) -> tuple[int, int | None]:
    """Return the first rendered line and the line count of a file read, or `(1, None)` for other reads."""
    match metadata:
        case {'kind': 'file', 'visible_ranges': [[int() as start, *_], *_], 'total_lines': int() as total}:
            return start, total
        case _:
            return 1, None
