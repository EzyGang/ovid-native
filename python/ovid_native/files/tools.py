from typing import Unpack

from ovid_core.tools.access import CallAccess
from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolApproval, ToolEffect

from ovid_native.files.edit_modes import EditModeState
from ovid_native.files.edit_tools import build_tool_edit_result
from ovid_native.files.models import WorkspaceFilesToolResult, WorkspaceWriteRequest
from ovid_native.files.script_results import EditScriptResult
from ovid_native.files.secret_labels import reject_secret_labels
from ovid_native.files.written_paths import describe_written_files
from ovid_native.workspace.evidence import capture_source_presentation
from ovid_native.workspace.models import WorkspaceFilesProvider
from ovid_native.workspace.toolsets import ToolText, WorkspaceTool


FILES_TOOL_INSTRUCTIONS = (
    'Use the read tool for text files and directory trees. A relative path starts at the workspace root and cannot '
    'leave it. An absolute path can point inside or outside the workspace root. A path accepts :N, :N-M, :N+K, :N-, '
    'or comma-separated ranges, and semicolons separate targets. A read returns at most 300 lines per open range and '
    '3000 lines per call, with exact continuation selectors. Nested directories show at most 12 children. Read a '
    'subdirectory path to expand an abbreviated node. Use edit to change a part of a file. Use write to create a file '
    'with its missing parent folders or to overwrite a complete file. An edit rejects source lines that were not '
    'rendered or that changed after rendering. The edit schema and source presentation can change between model '
    'steps; follow the current definitions. In Hashline mode, exact source rendered by a tool as `[path#4hex]` '
    'followed by `LINE:2hex|text` may be edited directly. Path-only search results and content format reads do not '
    'authorize edits.'
)
WRITE_DESCRIPTION = 'Create a text file and missing parent folders, or overwrite a complete existing file.'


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

    async def describe_access(
        self, context: ToolExecutionContext[Deps], arguments: WorkspaceWriteRequest
    ) -> CallAccess:
        del context
        return describe_written_files(arguments)

    async def execute(
        self,
        context: ToolExecutionContext[Deps],
        arguments: WorkspaceWriteRequest,
    ) -> WorkspaceFilesToolResult:
        await reject_secret_labels(context.redactor, self._provider, arguments)
        written = await self._provider.write_file(arguments)
        selection = self._state.current
        presentation = capture_source_presentation(selection.mode, selection.generation)
        result = build_tool_edit_result(written, presentation, script_call=context.script_call)
        if context.script_call:
            return result

        change = written.changes[0]
        action = 'Created' if change.operation == 'create' else 'Overwrote the existing file'
        outcome = f'{action} {change.path}.'
        content = f'{result.content}\n\n{outcome}' if written.post_edit_sources else outcome
        return result.model_copy(update={'content': content})
