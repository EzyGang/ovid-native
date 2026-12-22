from abc import abstractmethod
from collections.abc import Awaitable
from typing import Any, Literal, Unpack

from ovid_core.models import BaseModel
from ovid_core.tools.base import ToolExecutionContext, ToolGrammar, ToolPresentation
from ovid_core.tools.models import ToolApproval, ToolEffect
from pydantic import Field, TypeAdapter

from ovid_native import _native
from ovid_native.files.edit_modes import EditMode
from ovid_native.files.hashline import HASHLINE_EXAMPLES, HASHLINE_GRAMMAR
from ovid_native.files.models import (
    ApplyPatchEditRequest,
    HashlineEditRequest,
    PatchEditRequest,
    ReplaceEditRequest,
    WorkspaceEditResult,
    WorkspaceFilesToolResult,
    WorkspacePostEditSource,
)
from ovid_native.files.tool_metadata import WorkspaceEditToolMetadata
from ovid_native.workspace.evidence import (
    WorkspaceSourceLineClaim,
    WorkspaceSourcePresentation,
    build_observation_metadata,
)
from ovid_native.workspace.models import WorkspaceFilesProvider
from ovid_native.workspace.toolsets import ToolText, WorkspaceTool


REPLACE_DESCRIPTION = (
    'Replace the smallest unique old string in an existing workspace file. Add surrounding context when the old string '
    'is ambiguous. Every changed source line must have been rendered and remain unchanged.'
)
PATCH_DESCRIPTION = (
    'Apply structured patch hunks to one workspace path. Hunk rows use @@ headers and space, -, or + prefixes. '
    'Existing source lines must have been rendered. The complete request is preflighted before commit. Example: '
    '{"path": "src/app.py", "edits": [{"operation": "update", "diff": "@@\\n def run():\\n-    return 1\\n+    '
    'return 2"}]}'
)
APPLY_PATCH_DESCRIPTION = (
    'Apply a multi-file patch envelope beginning with *** Begin Patch and ending with *** End Patch. Use Add File, '
    'Update File, optional Move to, and Delete File headers. Existing source lines must have been rendered. Example:\n'
    '*** Begin Patch\n*** Update File: src/app.py\n@@\n def run():\n-    return 1\n+    return 2\n'
    '*** Add File: src/new.py\n+value = 1\n*** Delete File: src/old.py\n*** End Patch'
)
HASHLINE_DESCRIPTION = (
    'Edit workspace files with a Hashline patch:\n'
    '*** Begin Patch\n[path#TAG]\nstatements\n*** End Patch\n'
    'Write one [path#TAG] header per file. One envelope can hold the sections of several files. TAG is the 4-hex '
    'tag from the latest render of that file. Brackets in a path need no escape, and \\[ and \\] also work. Write '
    'a backslash in a path as \\\\. Anchors A and B are LINE:hh, copied from rendered LINE:hh|text rows. When TAG '
    'names the current file content, an anchor can be LINE without :hh. All line numbers refer to the file before '
    'this request.\n'
    'Statements:\n'
    'PUT A: or PUT A.=B: replace line A, or lines A to B inclusive.\n'
    'PUT A*: replaces the syntax block that starts at A.\n'
    'PUT <A: and PUT >A: insert before or after line A. PUT >A*: inserts after the block that starts at A.\n'
    'PUT <^: and PUT >$: insert at the start or end of the file.\n'
    'Body rows follow these statements and start with +. The text after + is the line. A lone + is a blank line.\n'
    'CUT A, CUT A.=B, or CUT A* [@name] deletes a line, lines, or a block and keeps them in a register.\n'
    'PUT LOC [@name], with no colon and no body, pastes a register at any PUT locator LOC, a range included.\n'
    'Without @name, the anonymous register is used. It lasts for one request. Named registers persist between '
    'requests in the same session. In one request, put each CUT before the paste that uses it.\n'
    'REM deletes the file. MV dest moves the file to a new path. Use a JSON string when dest has spaces. Use one REM '
    'or MV per file, after a complete render of the file.\n'
    'Replaced ranges, replaced blocks, and cuts must not overlap. The complete request is checked before the first '
    'write. A changed, unseen, or missing anchor fails. The error then shows the current rows with a new tag. Send '
    'the edit again with that tag. Use write to create a file. Anchors re-rendered in a result replace earlier ones.\n'
    f'Examples:\n{"".join(HASHLINE_EXAMPLES)}'
)


class EditScriptFile(BaseModel):
    operation: Literal['create', 'update', 'delete', 'move']
    path: str = Field(description='The path before the change.')
    destination: str | None = Field(description='The new path after a move.')
    tag: str | None = Field(
        description='The new tag for the next `edit` or `write` of the file. Null after a delete, '
        'or when the file is too large to edit.'
    )
    lines: tuple[WorkspaceSourceLineClaim, ...] = Field(
        description='The lines around the change, with their new line numbers. The next edit can change them.'
    )


class EditScriptResult(BaseModel):
    files: tuple[EditScriptFile, ...]
    commit_complete: bool = Field(description='False when only the changes in `files` were written.')
    fuzzy_confidence: float | None = Field(description='Set only when the old text matched approximately.')


class _WorkspaceEditTool[Deps, Args: BaseModel](WorkspaceTool[Deps, Args, WorkspaceFilesToolResult]):
    result_type = WorkspaceFilesToolResult
    script_result_type = EditScriptResult
    presentation = ToolPresentation(wire_name='edit')
    approval = ToolApproval(required=True, reason='Modify workspace files')
    effect = ToolEffect(kind='workspace_write', replay='unsafe')
    timeout_seconds = 30.0

    def __init__(
        self,
        *,
        provider: WorkspaceFilesProvider,
        mutation: _native.NativeWorkspaceMutation,
        presentation: WorkspaceSourcePresentation,
        **text: Unpack[ToolText],
    ) -> None:
        super().__init__(**text)
        self._provider = provider
        self._mutation = mutation
        self._presentation = presentation

    async def execute(
        self,
        context: ToolExecutionContext[Deps],
        arguments: Args,
    ) -> WorkspaceFilesToolResult:
        result = await self._apply(arguments)
        return build_tool_edit_result(result, self._presentation, script_call=context.script_call)

    @abstractmethod
    def _apply(self, arguments: Args) -> Awaitable[WorkspaceEditResult]: ...


class ReplaceEditTool[Deps](_WorkspaceEditTool[Deps, ReplaceEditRequest]):
    id = 'ovid_native.files.edit.replace'
    description = REPLACE_DESCRIPTION
    args_type = ReplaceEditRequest

    def _apply(self, arguments: ReplaceEditRequest) -> Awaitable[WorkspaceEditResult]:
        return self._provider.replace(arguments, mutation=self._mutation)


class PatchEditTool[Deps](_WorkspaceEditTool[Deps, PatchEditRequest]):
    id = 'ovid_native.files.edit.patch'
    description = PATCH_DESCRIPTION
    args_type = PatchEditRequest

    def _apply(self, arguments: PatchEditRequest) -> Awaitable[WorkspaceEditResult]:
        return self._provider.patch(arguments, mutation=self._mutation)


class ApplyPatchEditTool[Deps](_WorkspaceEditTool[Deps, ApplyPatchEditRequest]):
    id = 'ovid_native.files.edit.apply_patch'
    description = APPLY_PATCH_DESCRIPTION
    args_type = ApplyPatchEditRequest
    presentation = ToolPresentation(wire_name='edit', input_format='text')

    def _apply(self, arguments: ApplyPatchEditRequest) -> Awaitable[WorkspaceEditResult]:
        return self._provider.apply_patch(arguments, mutation=self._mutation)


class HashlineEditTool[Deps](_WorkspaceEditTool[Deps, HashlineEditRequest]):
    id = 'ovid_native.files.edit.hashline'
    description = HASHLINE_DESCRIPTION
    args_type = HashlineEditRequest
    presentation = ToolPresentation(
        wire_name='edit',
        input_format='text',
        grammar=ToolGrammar(syntax='lark', definition=HASHLINE_GRAMMAR),
    )

    def _apply(self, arguments: HashlineEditRequest) -> Awaitable[WorkspaceEditResult]:
        return self._provider.apply_hashline(arguments, mutation=self._mutation)


EDIT_MODE_TOOLS: dict[EditMode, type[_WorkspaceEditTool[Any, Any]]] = {
    EditMode.HASHLINE: HashlineEditTool,
    EditMode.REPLACE: ReplaceEditTool,
    EditMode.PATCH: PatchEditTool,
    EditMode.APPLY_PATCH: ApplyPatchEditTool,
}
_EDIT_TOOL_METADATA_ADAPTER = TypeAdapter(WorkspaceEditToolMetadata)


def build_tool_edit_result(
    edit: WorkspaceEditResult,
    presentation: WorkspaceSourcePresentation,
    *,
    script_call: bool = False,
) -> WorkspaceFilesToolResult:
    metadata = _EDIT_TOOL_METADATA_ADAPTER.validate_python(
        {
            **edit.model_dump(mode='json', exclude={'post_edit_sources'}),
            'source_presentation': presentation.model_dump(mode='json'),
            'observations': [
                build_observation_metadata(source.observation, [line.line_number for line in source.lines])
                for source in edit.post_edit_sources
            ],
        }
    )
    if not script_call:
        return WorkspaceFilesToolResult(content=_render_edit(edit, presentation), metadata=metadata)

    metadata['changed_paths'] = list(dict.fromkeys(change.destination or change.path for change in edit.changes))
    rows = {source.path: source.lines for source in edit.post_edit_sources}
    script_result = EditScriptResult(
        files=tuple(
            EditScriptFile(
                operation=change.operation,
                path=change.path,
                destination=change.destination,
                tag=None if change.observation is None else change.observation.tag,
                lines=tuple(
                    WorkspaceSourceLineClaim(line_number=line.line_number, text=line.text)
                    for line in rows.get(change.destination or change.path, ())
                ),
            )
            for change in edit.changes
        ),
        commit_complete=edit.commit_complete,
        fuzzy_confidence=edit.confidence if edit.matching_strategy == 'fuzzy' else None,
    )
    return WorkspaceFilesToolResult(content=script_result.model_dump(mode='json'), metadata=metadata)


def _render_edit(edit: WorkspaceEditResult, presentation: WorkspaceSourcePresentation) -> str:
    rendered = {source.path for source in edit.post_edit_sources}
    sections = [_render_post(source, presentation) for source in edit.post_edit_sources]
    unrendered = [
        f'{change.operation}: {change.path} -> {change.destination}'
        if change.destination
        else f'{change.operation}: {change.path}'
        for change in edit.changes
        if (change.destination or change.path) not in rendered
    ]
    if unrendered:
        sections.append(', '.join(unrendered))
    if edit.matching_strategy == 'fuzzy' and edit.confidence is not None:
        sections.append(f'[Fuzzy match applied with confidence {edit.confidence:.2f}. Check the edited lines]')
    if not edit.commit_complete:
        sections.append('[Commit incomplete: only the changes shown were written. Reread the files before you retry]')

    return '\n\n'.join(sections)


def _render_post(source: WorkspacePostEditSource, presentation: WorkspaceSourcePresentation) -> str:
    if presentation.format == 'hashline':
        return source.render()

    rows = [f'[{source.path}]']
    rows.extend(f'{line.line_number}:{line.text}' for line in source.lines)

    return '\n'.join(rows)
