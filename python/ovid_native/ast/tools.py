import asyncio

from ovid_core.tools.access import CallAccess
from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolApproval, ToolEffect

from ovid_native.ast.errors import AstProposalNotFoundError
from ovid_native.ast.models import (
    AstMatch,
    AstRewriteApplyRequest,
    AstRewriteApplyToolContent,
    AstRewriteApplyToolResult,
    AstRewritePreviewRequest,
    AstRewritePreviewToolContent,
    AstRewritePreviewToolResult,
    AstSearchRequest,
    AstSearchResult,
    AstSearchToolContent,
    AstSearchToolResult,
)
from ovid_native.workspace.access import describe_paths, describe_search
from ovid_native.workspace.evidence import (
    EditableSourceGroup,
    WorkspaceSourcePresenter,
    WorkspaceSourceSpanClaim,
    normalize_terminal_span_end,
)
from ovid_native.workspace.models import WorkspaceAstProvider
from ovid_native.workspace.toolsets import WorkspaceResultTool, WorkspaceSourceTool, WorkspaceSourceToolset


AST_GREP_DESCRIPTION = (
    'Search source code by syntax structure using ast-grep. Use when call, declaration, import, or expression shape '
    'matters. `$NAME` captures one node, `$_` matches one node, and `$$$ARGS` captures zero or more nodes. Parse '
    'issues mean the query was not evaluated for those files.'
)
AST_EDIT_PREVIEW_DESCRIPTION = (
    'Preview syntax-aware rewrites. Patterns match AST structure and captured metavariables are substituted into '
    'replacements. The tool writes nothing and returns a proposal ID for explicit application.'
)
AST_EDIT_APPLY_DESCRIPTION = (
    'Apply one previously previewed AST rewrite. Requires the proposal ID returned by `ast_edit_preview`. Application '
    'fails if the proposal expired or any affected file changed after preview.'
)
AST_TOOL_INSTRUCTIONS = (
    'Use ast_grep when syntax shape matters more than text. Patterns must parse in the target language. $NAME captures '
    'one node, $_ matches one node without binding, and $$$ARGS captures zero or more nodes. Reusing the same '
    'metavariable requires the same syntax in every position. Use ast_edit_preview for repeated structural changes, '
    'inspect its proposed changes, then use ast_edit_apply with the returned proposal ID. Parse issues are failures '
    'for those files, not evidence of no match.'
)


class AstGrepTool[Deps](WorkspaceSourceTool[Deps, WorkspaceAstProvider, AstSearchRequest, AstSearchToolResult]):
    id = 'ovid_native.ast.grep'
    description = AST_GREP_DESCRIPTION
    presentation = ToolPresentation(wire_name='ast_grep')
    args_type = AstSearchRequest
    result_type = AstSearchToolResult
    script_result_type = AstSearchToolContent
    timeout_seconds = 30.0

    async def describe_access(self, context: ToolExecutionContext[Deps], arguments: AstSearchRequest) -> CallAccess:
        del context
        return describe_search(arguments.scan.paths)

    async def execute(
        self,
        context: ToolExecutionContext[Deps],
        arguments: AstSearchRequest,
    ) -> AstSearchToolResult:
        result = await self._provider.search(arguments)
        return await self._present_result(
            context, result, _build_ast_source_groups, _build_ast_notices(result, arguments.offset)
        )


class AstSourceToolset[Deps](WorkspaceSourceToolset[Deps, WorkspaceAstProvider]):
    id = 'ovid_native.ast.source'


class AstEditPreviewTool[Deps](
    WorkspaceResultTool[Deps, WorkspaceAstProvider, AstRewritePreviewRequest, AstRewritePreviewToolResult]
):
    id = 'ovid_native.ast.edit_preview'
    description = AST_EDIT_PREVIEW_DESCRIPTION
    presentation = ToolPresentation(wire_name='ast_edit_preview')
    args_type = AstRewritePreviewRequest
    result_type = AstRewritePreviewToolResult
    script_result_type = AstRewritePreviewToolContent
    effect = ToolEffect(kind='read', replay='safe')
    timeout_seconds = 30.0

    async def describe_access(
        self, context: ToolExecutionContext[Deps], arguments: AstRewritePreviewRequest
    ) -> CallAccess:
        del context
        return describe_search(arguments.scan.paths)

    async def _build_content(self, arguments: AstRewritePreviewRequest) -> AstRewritePreviewToolContent:
        return AstRewritePreviewToolContent(preview=await self._provider.preview_rewrite(arguments))


class AstEditApplyTool[Deps](
    WorkspaceResultTool[Deps, WorkspaceAstProvider, AstRewriteApplyRequest, AstRewriteApplyToolResult]
):
    id = 'ovid_native.ast.edit_apply'
    description = AST_EDIT_APPLY_DESCRIPTION
    presentation = ToolPresentation(wire_name='ast_edit_apply')
    args_type = AstRewriteApplyRequest
    result_type = AstRewriteApplyToolResult
    script_result_type = AstRewriteApplyToolContent
    approval = ToolApproval(required=True, reason='Apply a staged structural rewrite to workspace files')
    effect = ToolEffect(kind='workspace_write', replay='unsafe')
    timeout_seconds = 30.0

    async def describe_access(
        self, context: ToolExecutionContext[Deps], arguments: AstRewriteApplyRequest
    ) -> CallAccess:
        del context
        try:
            paths = await self._provider.list_rewrite_paths(arguments.proposal_id)
        except AstProposalNotFoundError:
            return CallAccess()
        return describe_paths(paths, 'write')

    async def execute(
        self, context: ToolExecutionContext[Deps], arguments: AstRewriteApplyRequest
    ) -> AstRewriteApplyToolResult:
        result = await super().execute(context, arguments)
        if not context.script_call:
            return result

        applied = AstRewriteApplyToolContent.model_validate(result.content).result
        return AstRewriteApplyToolResult(
            content=result.content, metadata={'changed_paths': [file.path for file in applied.files]}
        )

    async def _build_content(self, arguments: AstRewriteApplyRequest) -> AstRewriteApplyToolContent:
        return AstRewriteApplyToolContent(result=await self._provider.apply_rewrite(arguments))


def _build_ast_notices(result: AstSearchResult, offset: int) -> list[str]:
    shown_end = offset + len(result.matches)
    rows: list[str] = []
    if not result.matches:
        rows.append(
            f'No matches at offset={offset} ({result.total_matches} in total).'
            if result.total_matches
            else f'No matches ({result.files_searched} files searched).'
        )
    elif result.total_matches > shown_end:
        rows.append(
            f'Matches {offset + 1}-{shown_end} of {result.total_matches} shown: continue with offset={shown_end}.'
        )
    if result.unsupported_files:
        rows.append(f'Skipped files with no supported language: {result.unsupported_files}.')
    rows.extend(
        f'Issue: {issue.path}: {issue.message}.' if issue.path else f'Issue: {issue.message}.'
        for issue in result.issues
    )
    return rows


async def _build_ast_source_groups(
    result: AstSearchResult,
    presenter: WorkspaceSourcePresenter,
) -> tuple[EditableSourceGroup, ...]:
    grouped: dict[str, list[AstMatch]] = {}
    for match in result.matches:
        grouped.setdefault(match.path, []).append(match)
    return tuple(
        await asyncio.gather(*(_observe_ast_path(path, matches, presenter) for path, matches in grouped.items()))
    )


async def _observe_ast_path(
    path: str,
    matches: list[AstMatch],
    presenter: WorkspaceSourcePresenter,
) -> EditableSourceGroup:
    claimed = {line.line_number: line.text for match in matches for line in match.source_lines}
    spans = tuple(
        WorkspaceSourceSpanClaim(
            start_line=match.range.start.line,
            start_byte=match.range.start.byte_offset,
            end_line=end_line,
            end_byte=end_byte,
        )
        for match in matches
        for end_line, end_byte in (
            normalize_terminal_span_end(
                end_line=match.range.end.line,
                end_column=match.range.end.column,
                end_byte=match.range.end.byte_offset,
                claimed_lines=claimed,
            ),
        )
    )
    return await presenter.observe_lines(path=path, lines=claimed, spans=spans, purpose='ast_grep')
