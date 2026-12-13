from typing import Unpack

from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolApproval, ToolEffect

from ovid_native.files.edit_modes import EditModeState
from ovid_native.files.edit_tools import build_tool_edit_result
from ovid_native.files.models import (
    WorkspaceCreateRequest,
    WorkspaceFilesToolResult,
    WorkspaceReplaceRequest,
    WorkspaceWriteRequest,
)
from ovid_native.workspace.evidence import capture_source_presentation
from ovid_native.workspace.models import WorkspaceFilesProvider
from ovid_native.workspace.toolsets import ToolText, WorkspaceTool


FILES_TOOL_INSTRUCTIONS = (
    'Use the read tool for workspace text files and directory trees. A workspace path accepts :N, :N-M, :N+K, :N-, '
    'or comma-separated ranges, and semicolons separate targets. A read returns at most 300 lines per open range and '
    '3000 lines per call, with exact continuation selectors. Nested directories show at most 12 children. Read a '
    'subdirectory path to expand an abbreviated node. Use edit for existing-file changes, and write for explicit file '
    'creation or guarded whole-file replacement. Existing-file mutations reject source lines that were not rendered '
    'or that changed after rendering. The edit schema and source presentation can change between model steps; follow '
    'the current definitions. In Hashline mode, exact source rendered by a tool as `[path#4hex]` followed by '
    '`LINE:2hex|text` may be edited directly. Path-only search results and content format reads do not authorize edits.'
)
WRITE_DESCRIPTION = (
    'Create a workspace text file, or replace a complete existing file guarded by the four-hex observation from read.'
)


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
            result = await self._provider.replace_file(_build_replace_request(arguments))
        selection = self._state.current
        return build_tool_edit_result(result, capture_source_presentation(selection.mode, selection.generation))


def _build_replace_request(arguments: WorkspaceWriteRequest) -> WorkspaceReplaceRequest:
    return WorkspaceReplaceRequest(
        path=arguments.path,
        content=arguments.content,
        expected_observation=arguments.expected_observation or '',
    )
