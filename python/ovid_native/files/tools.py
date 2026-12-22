from typing import Literal, Self, Unpack

from ovid_core.models import BaseModel
from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolApproval, ToolEffect
from pydantic import Field, model_validator

from ovid_native.files.edit_modes import EditModeState
from ovid_native.files.edit_tools import EditScriptResult, build_tool_edit_result
from ovid_native.files.models import WorkspaceCreateRequest, WorkspaceFilesToolResult, WorkspaceReplaceRequest
from ovid_native.workspace.evidence import capture_source_presentation
from ovid_native.workspace.models import WorkspaceFilesProvider
from ovid_native.workspace.toolsets import ToolText, WorkspaceTool


FILES_TOOL_INSTRUCTIONS = (
    'Use the read tool for text files and directory trees. A relative path starts at the workspace root and cannot '
    'leave it. An absolute path can point inside or outside the workspace root. A path accepts :N, :N-M, :N+K, :N-, '
    'or comma-separated ranges, and semicolons separate targets. A read returns at most 300 lines per open range and '
    '3000 lines per call, with exact continuation selectors. Nested directories show at most 12 children. Read a '
    'subdirectory path to expand an abbreviated node. Use edit for existing-file changes, and write to create a file '
    'with its missing parent folders or to replace a whole file. Existing-file mutations reject source lines that were '
    'not rendered or that changed after rendering. The edit schema and source presentation can change between model '
    'steps; follow the current definitions. In Hashline mode, exact source rendered by a tool as `[path#4hex]` '
    'followed by `LINE:2hex|text` may be edited directly. Path-only search results and content format reads do not '
    'authorize edits.'
)
WRITE_DESCRIPTION = 'Create a text file and its missing parent folders, or replace a complete existing file.'


class WorkspaceWriteRequest(BaseModel):
    path: str = Field(min_length=1)
    content: str
    operation: Literal['create', 'replace'] = 'create'
    tag: str | None = Field(
        default=None,
        pattern=r'^[0-9A-Fa-f]{4}$',
        description=(
            'Only for replace, which requires it: the four hex digits of TAG in the `[path#TAG]` header of a '
            'whole-file read (no line range), or of the latest write or edit result of the file. Never invent a tag.'
        ),
    )

    @model_validator(mode='after')
    def validate_tag(self) -> Self:
        if self.operation == 'replace' and self.tag is None:
            raise ValueError(
                f'replace requires tag. Read {self.path} without a line range and use the tag of its '
                f'[{self.path}#TAG] header'
            )
        if self.operation == 'create' and self.tag is not None:
            raise ValueError('create does not accept tag')
        return self


class WriteTool[Deps](WorkspaceTool[Deps, WorkspaceWriteRequest, WorkspaceFilesToolResult]):
    id = 'ovid_native.files.write'
    description = WRITE_DESCRIPTION
    presentation = ToolPresentation(wire_name='write')
    args_type = WorkspaceWriteRequest
    result_type = WorkspaceFilesToolResult
    script_result_type = EditScriptResult
    approval = ToolApproval(required=True, reason='Create or replace a workspace file')
    effect = ToolEffect(kind='workspace_write', replay='unsafe')
    timeout_seconds = 30.0

    def __init__(self, *, provider: WorkspaceFilesProvider, state: EditModeState, **text: Unpack[ToolText]) -> None:
        super().__init__(**text)
        self._provider = provider
        self._state = state

    async def execute(
        self,
        context: ToolExecutionContext[Deps],
        arguments: WorkspaceWriteRequest,
    ) -> WorkspaceFilesToolResult:
        if arguments.operation == 'create':
            result = await self._provider.create_file(
                WorkspaceCreateRequest(path=arguments.path, content=arguments.content)
            )
        else:
            result = await self._provider.replace_file(
                WorkspaceReplaceRequest.model_validate(arguments.model_dump(include={'path', 'content', 'tag'}))
            )
        selection = self._state.current
        presentation = capture_source_presentation(selection.mode, selection.generation)
        return build_tool_edit_result(result, presentation, script_call=context.script_call)
