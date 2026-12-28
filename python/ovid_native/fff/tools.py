import re
from collections.abc import Mapping
from pathlib import Path

from ovid_core.tools.access import CallAccess
from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolEffect, ToolResult

from ovid_native.fff._sources import build_fff_source_groups
from ovid_native.fff.models import (
    FffFindRequest,
    FffFindToolContent,
    FffFindToolResult,
    FffGrepMode,
    FffGrepRequest,
    FffGrepResult,
    FffGrepToolContent,
    FffGrepToolRequest,
    FffGrepToolResult,
    FffMultiGrepRequest,
    FffMultiGrepToolContent,
    FffMultiGrepToolRequest,
    FffMultiGrepToolResult,
)
from ovid_native.search.artifacts import find_artifact_files
from ovid_native.search.engine import grep_artifacts
from ovid_native.search.models import GrepPatternMode, GrepRequest, GrepResult
from ovid_native.search.tools import GlobTool, build_artifact_source_groups, build_grep_notices
from ovid_native.workspace.access import describe_search
from ovid_native.workspace.models import WorkspaceFffProvider
from ovid_native.workspace.toolsets import (
    WorkspaceResultTool,
    WorkspaceSourceTool,
    WorkspaceSourceToolset,
    build_file_page_notices,
)


_PATH_HINT = (
    'A relative constraints.include path starts at the workspace root, and a folder includes all files below it. Use '
    '**/key.txt or *.py to match at each depth. An absolute path can point inside or outside the workspace root. '
    'Outside results come last, with absolute paths. Exclude paths and git_status apply only to workspace files.'
)
FIND_DESCRIPTION = (
    'Find files or directories by approximate path. FFF tolerates typos and ranks likely paths. Use short one- or '
    f'two-term queries. {_PATH_HINT} Each call scans an outside folder again. An empty result does not prove absence.'
)
GREP_DESCRIPTION = (
    'Search file content using plain, regex, fuzzy, or auto matching. Use fuzzy or auto when spelling or naming may '
    f'vary. Auto searches a query that is not a valid regex as plain text. {_PATH_HINT} Outside files use plain or '
    'regex matching. Results paginate by file offset.'
)
MULTI_GREP_DESCRIPTION = (
    'Search content for lines matching any of several literal patterns. Use for snake_case, PascalCase, camelCase, '
    f'aliases, or related identifiers in one call. Patterns use OR semantics and are never regexes. {_PATH_HINT}'
)
_ARTIFACT_HINT = (
    'To search the full text of saved tool output, put its `artifact://<id>` addresses in constraints.include, '
    'without globs.'
)


class FffGlobTool[Deps](GlobTool[Deps]):
    id = 'ovid_native.fff.glob'


class FffFindTool[Deps](WorkspaceResultTool[Deps, WorkspaceFffProvider, FffFindRequest, FffFindToolResult]):
    id = 'ovid_native.fff.find_files'
    presentation = ToolPresentation(wire_name='find_files')
    description = FIND_DESCRIPTION
    args_type = FffFindRequest
    result_type = FffFindToolResult
    script_result_type = FffFindToolContent
    effect = ToolEffect(kind='read', replay='safe')
    timeout_seconds = 10.0

    async def describe_access(self, context: ToolExecutionContext[Deps], arguments: FffFindRequest) -> CallAccess:
        del context
        return describe_search(arguments.constraints.include)

    async def _build_content(self, arguments: FffFindRequest) -> FffFindToolContent:
        return FffFindToolContent(result=await self._provider.find(arguments))


class _FffSourceTool[Deps, Args: FffGrepToolRequest | FffMultiGrepToolRequest, Result: ToolResult](
    WorkspaceSourceTool[Deps, WorkspaceFffProvider, Args, Result]
):
    timeout_seconds = 10.0

    async def describe_access(self, context: ToolExecutionContext[Deps], arguments: Args) -> CallAccess:
        del context
        return describe_search(arguments.constraints.include)


class FffGrepTool[Deps](_FffSourceTool[Deps, FffGrepToolRequest, FffGrepToolResult]):
    id = 'ovid_native.fff.grep'
    presentation = ToolPresentation(wire_name='grep')
    description = GREP_DESCRIPTION
    args_type = FffGrepToolRequest
    result_type = FffGrepToolResult
    script_result_type = FffGrepToolContent
    artifact_hint = f'{_ARTIFACT_HINT} Fuzzy mode searches an artifact as plain text.'

    async def execute(self, context: ToolExecutionContext[Deps], arguments: FffGrepToolRequest) -> FffGrepToolResult:
        artifacts = await find_artifact_files(self._artifacts, context, arguments.constraints.include)
        if artifacts:
            modes: dict[FffGrepMode, GrepPatternMode] = {
                'plain': 'literal',
                'regex': 'regex',
                'fuzzy': 'literal',
                'auto': 'auto',
            }
            artifact_result = await _grep_fff_artifacts(
                artifacts, arguments, pattern=arguments.query, mode=modes[arguments.mode]
            )
            return await self._present_result(
                context, artifact_result, build_artifact_source_groups, build_grep_notices(artifact_result)
            )

        result = await self._provider.grep(arguments)
        return await self._present_result(context, result, build_fff_source_groups, _build_fff_notices(result))


class FffMultiGrepTool[Deps](_FffSourceTool[Deps, FffMultiGrepToolRequest, FffMultiGrepToolResult]):
    id = 'ovid_native.fff.multi_grep'
    presentation = ToolPresentation(wire_name='multi_grep')
    description = MULTI_GREP_DESCRIPTION
    args_type = FffMultiGrepToolRequest
    result_type = FffMultiGrepToolResult
    script_result_type = FffMultiGrepToolContent
    artifact_hint = _ARTIFACT_HINT

    async def execute(
        self,
        context: ToolExecutionContext[Deps],
        arguments: FffMultiGrepToolRequest,
    ) -> FffMultiGrepToolResult:
        artifacts = await find_artifact_files(self._artifacts, context, arguments.constraints.include)
        if artifacts:
            pattern = '|'.join(re.escape(text) for text in arguments.patterns)
            artifact_result = await _grep_fff_artifacts(artifacts, arguments, pattern=pattern, mode='regex')
            return await self._present_result(
                context, artifact_result, build_artifact_source_groups, build_grep_notices(artifact_result)
            )

        result = await self._provider.grep_multiple(arguments)
        return await self._present_result(context, result, build_fff_source_groups, _build_fff_notices(result))


class FffSourceToolset[Deps](WorkspaceSourceToolset[Deps, WorkspaceFffProvider]):
    id = 'ovid_native.fff.source'


async def _grep_fff_artifacts(
    files: Mapping[str, Path],
    arguments: FffGrepRequest | FffMultiGrepRequest,
    *,
    pattern: str,
    mode: GrepPatternMode,
) -> GrepResult:
    return await grep_artifacts(
        files,
        GrepRequest(
            pattern=pattern,
            mode=mode,
            case_sensitive=not arguments.smart_case or pattern != pattern.lower(),
            file_offset=arguments.file_offset,
            file_limit=arguments.limit,
            matches_per_file=arguments.matches_per_file,
            context_before=arguments.context_before,
            context_after=arguments.context_after,
            timeout_seconds=arguments.timeout_seconds,
        ),
    )


def _build_fff_notices(result: FffGrepResult) -> list[str]:
    rows: list[str] = []
    if not result.matches:
        rows.append(f'No matches ({result.files_searched} files searched).')
    if result.fallback_from is not None:
        rows.append(f'No {result.fallback_from} matches, so {result.actual_mode} matching was used.')
    reasons = {
        'time_budget_reached': 'the search time budget was reached',
        'index_incomplete': 'the file index is still building, so some files were not searched',
    }
    rows.extend(build_file_page_notices(reasons.get(result.completion), result.next_file_offset))
    return rows
