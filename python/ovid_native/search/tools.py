from ovid_core.tools.access import CallAccess
from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolEffect

from ovid_native.search.artifacts import find_artifact_files
from ovid_native.search.engine import grep_artifacts
from ovid_native.search.models import (
    GlobRequest,
    GlobToolContent,
    GlobToolResult,
    GrepFileMatches,
    GrepResult,
    GrepToolContent,
    GrepToolRequest,
    GrepToolResult,
)
from ovid_native.workspace.access import describe_search
from ovid_native.workspace.evidence import (
    EditableSourceGroup,
    WorkspaceSourcePresenter,
    build_match_span,
    build_unobserved_group,
)
from ovid_native.workspace.models import WorkspaceSearchProvider
from ovid_native.workspace.toolsets import (
    WorkspaceResultTool,
    WorkspaceSourceTool,
    WorkspaceSourceToolset,
    build_file_page_notices,
)


GLOB_DESCRIPTION = (
    'Find workspace files and directories by path or glob pattern. Results respect ignore rules by default and are '
    'bounded. Directories end with `/`. A timeout or limit marks the result incomplete, so an empty incomplete result '
    'does not prove absence.'
)
GREP_DESCRIPTION = (
    'Search workspace file contents using embedded ripgrep. Use regex for text and configuration searches. Results '
    'are grouped and paginated by file so one hot file cannot consume the response. Partial large-file coverage, '
    'limits, and timeouts are reported.'
)
SEARCH_TOOL_INSTRUCTIONS = (
    'Use glob to discover workspace paths and grep to search file content. Narrow broad grep searches with paths or '
    'glob results. Grep pages by matching files and limits matches within each file; use the returned next offset to '
    'continue. A timeout, scan limit, or partial large-file coverage does not prove absence.'
)


class GlobTool[Deps](WorkspaceResultTool[Deps, WorkspaceSearchProvider, GlobRequest, GlobToolResult]):
    id = 'ovid_native.search.glob'
    description = GLOB_DESCRIPTION
    presentation = ToolPresentation(wire_name='glob')
    args_type = GlobRequest
    result_type = GlobToolResult
    script_result_type = GlobToolContent
    effect = ToolEffect(kind='read', replay='safe')
    timeout_seconds = 5.0

    async def describe_access(self, context: ToolExecutionContext[Deps], arguments: GlobRequest) -> CallAccess:
        del context
        return describe_search(arguments.patterns)

    async def _build_content(self, arguments: GlobRequest) -> GlobToolContent:
        return GlobToolContent(result=await self._provider.glob(arguments))


class GrepTool[Deps](WorkspaceSourceTool[Deps, WorkspaceSearchProvider, GrepToolRequest, GrepToolResult]):
    id = 'ovid_native.search.grep'
    description = GREP_DESCRIPTION
    presentation = ToolPresentation(wire_name='grep')
    args_type = GrepToolRequest
    result_type = GrepToolResult
    script_result_type = GrepToolContent
    timeout_seconds = 30.0
    artifact_hint = (
        'To search the full text of saved tool output, put its `artifact://<id>` addresses in scan.paths, without '
        'workspace paths.'
    )

    async def describe_access(self, context: ToolExecutionContext[Deps], arguments: GrepToolRequest) -> CallAccess:
        del context
        return describe_search(arguments.scan.paths)

    async def execute(
        self,
        context: ToolExecutionContext[Deps],
        arguments: GrepToolRequest,
    ) -> GrepToolResult:
        artifacts = await find_artifact_files(self._artifacts, context, arguments.scan.paths)
        if artifacts:
            result = await grep_artifacts(artifacts, arguments)
            return await self._present_result(context, result, build_artifact_source_groups, build_grep_notices(result))

        result = await self._provider.grep(arguments)
        return await self._present_result(context, result, _build_grep_source_groups, build_grep_notices(result))


class SearchSourceToolset[Deps](WorkspaceSourceToolset[Deps, WorkspaceSearchProvider]):
    id = 'ovid_native.search.source'


def build_grep_notices(result: GrepResult) -> list[str]:
    rows = [
        f'{file.path}: {len(file.matches)} of {file.total_matches}{"" if file.total_matches_exact else "+"} '
        'matches shown.'
        for file in result.files
        if file.matches_truncated
    ]
    rows.extend(
        f'{file.path}: only the first {file.coverage.searched_bytes} of {file.coverage.total_bytes} bytes searched.'
        for file in result.files
        if not file.coverage.complete
    )
    if not result.files:
        rows.append(
            f'No matching files at this file_offset ({result.files_with_matches} in total).'
            if result.files_with_matches
            else f'No matches ({result.files_searched} files searched).'
        )
    if result.interpreted_as_literal:
        rows.append('The pattern was searched as a literal string.')
    skipped = (
        (result.skipped_binary_files, 'binary'),
        (result.skipped_encoding_files, 'not UTF-8'),
        (result.skipped_large_files, 'too large'),
    )
    if any(count for count, _ in skipped):
        rows.append(f'Skipped files: {", ".join(f"{count} {reason}" for count, reason in skipped if count)}.')
    reasons = {'file_limit_reached': 'the scan file limit was reached', 'deadline_reached': 'the search timed out'}
    rows.extend(build_file_page_notices(reasons.get(result.completion), result.next_file_offset))
    return rows


async def build_artifact_source_groups(
    result: GrepResult,
    presenter: WorkspaceSourcePresenter,
) -> tuple[EditableSourceGroup, ...]:
    del presenter
    return tuple(
        build_unobserved_group(path=file.path, lines=_collect_grep_lines(file), reason=None) for file in result.files
    )


async def _build_grep_source_groups(
    result: GrepResult,
    presenter: WorkspaceSourcePresenter,
) -> tuple[EditableSourceGroup, ...]:
    return tuple([await _build_grep_source_group(file, presenter) for file in result.files])


def _collect_grep_lines(file: GrepFileMatches) -> dict[int, str]:
    claimed: dict[int, str] = {}
    for match in file.matches:
        for line in match.matched_lines:
            claimed[line.line_number] = line.text
        for line in (*match.context_before, *match.context_after):
            if not line.truncated:
                claimed[line.line_number] = line.text
    return claimed


async def _build_grep_source_group(
    file: GrepFileMatches,
    presenter: WorkspaceSourcePresenter,
) -> EditableSourceGroup:
    claimed = _collect_grep_lines(file)
    spans = tuple(build_match_span(match.range, claimed) for match in file.matches)
    return await presenter.observe_lines(path=file.path, lines=claimed, spans=spans, purpose='grep')
