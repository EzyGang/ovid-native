from typing import Literal, Self, Unpack

from ovid_core.models import BaseModel
from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolApproval, ToolEffect
from pydantic import Field, model_validator

from ovid_native.files.edit_modes import EditModeState
from ovid_native.files.edit_tools import build_tool_edit_result
from ovid_native.files.models import WorkspaceCreateRequest, WorkspaceFilesToolResult, WorkspaceReplaceRequest
from ovid_native.workspace.evidence import capture_source_presentation
from ovid_native.workspace.models import WorkspaceFilesProvider
from ovid_native.workspace.toolsets import ToolText, WorkspaceTool


FILES_TOOL_INSTRUCTIONS = (
    'Use the read tool for text files and directory trees. A relative path starts at the workspace root and cannot '
    'leave it. An absolute path can point inside or outside the workspace root. A path accepts :N, :N-M, :N+K, :N-, '
    'or comma-separated ranges, and semicolons separate targets. A read returns at most 300 lines per open range and '
    '3000 lines per call, with exact continuation selectors. Nested directories show at most 12 children. Read a '
    'subdirectory path to expand an abbreviated node. Use edit for existing-file changes, and write for explicit file '
    'creation or guarded whole-file replacement. Existing-file mutations reject source lines that were not rendered '
    'or that changed after rendering. The edit schema and source presentation can change between model steps; follow '
    'the current definitions. In Hashline mode, exact source rendered by a tool as `[path#4hex]` followed by '
    '`LINE:2hex|text` may be edited directly. Path-only search results and content format reads do not authorize edits.'
)
WRITE_DESCRIPTION = (
    'Create a text file, or replace a complete existing file. The path is relative to the workspace root, or it is '
    'absolute and can point outside the workspace root. A replace needs the four-hex tag of a whole-file read (no '
    'line range), or of the latest write or edit result of the file.'
)


class WorkspaceWriteRequest(BaseModel):
    path: str = Field(min_length=1)
    content: str
    operation: Literal['create', 'replace'] = Field(
        default='create', description='create makes a new file. replace overwrites all of an existing file.'
    )
    expected_observation: str | None = Field(
        default=None,
        pattern=r'^[0-9A-Fa-f]{4}$',
        description='For replace: the tag of a whole-file read (no line range), or of the latest write or edit result.',
    )
    create_parents: bool = Field(default=False, description='For create: make the missing parent folders of the path.')

    @model_validator(mode='after')
    def validate_observation(self) -> Self:
        if self.operation == 'replace' and self.expected_observation is None:
            raise ValueError('replace requires expected_observation')
        if self.operation == 'create' and self.expected_observation is not None:
            raise ValueError('create does not accept expected_observation')
        if self.operation == 'replace' and self.create_parents:
            raise ValueError('replace does not accept create_parents')
        return self


class WriteTool[Deps](WorkspaceTool[Deps, WorkspaceWriteRequest, WorkspaceFilesToolResult]):
    id = 'ovid_native.files.write'
    description = WRITE_DESCRIPTION
    presentation = ToolPresentation(wire_name='write')
    args_type = WorkspaceWriteRequest
    result_type = WorkspaceFilesToolResult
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
        del context
        if arguments.operation == 'create':
            result = await self._provider.create_file(
                WorkspaceCreateRequest(
                    path=arguments.path,
                    content=arguments.content,
                    create_parents=arguments.create_parents,
                )
            )
        else:
            result = await self._provider.replace_file(
                WorkspaceReplaceRequest.model_validate(
                    arguments.model_dump(include={'path', 'content', 'expected_observation'})
                )
            )
        selection = self._state.current
        return build_tool_edit_result(result, capture_source_presentation(selection.mode, selection.generation))
