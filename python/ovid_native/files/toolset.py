from collections.abc import Mapping, Sequence
from typing import Any, cast

from ovid_core.runtime.context import RunContext
from ovid_core.tools.base import BaseTool, BaseToolset
from ovid_core.tools.models import ToolApproval

from ovid_native.files.edit_modes import EditMode, EditModeProvider, EditModeSelection, EditModeState
from ovid_native.files.edit_tools import EDIT_MODE_TOOLS
from ovid_native.workspace.evidence import capture_source_presentation
from ovid_native.workspace.models import WorkspaceFilesProvider, WorkspaceSession
from ovid_native.workspace.toolsets import BoundWorkspaceToolset, ToolText, WorkspaceStepToolset


class EditModeToolset[Deps](WorkspaceStepToolset[Deps]):
    id = 'ovid_native.files.edit_mode'
    approval = ToolApproval(required=True, reason='Modify workspace files')

    def __init__(
        self,
        *,
        provider: WorkspaceFilesProvider,
        state: EditModeState,
        workspace: WorkspaceSession,
        mode_providers: Sequence[EditModeProvider],
        tool_text: Mapping[EditMode, ToolText],
    ) -> None:
        self._provider = provider
        self._state = state
        self._workspace = workspace
        self._mode_providers = {provider.id: provider for provider in mode_providers}
        self._tool_text = tool_text

    async def prepare_for_step(self, context: RunContext[Deps]) -> BaseToolset[Deps]:
        del context
        mutation = self._state.capture()
        selection = EditModeSelection(mode=mutation.mode, generation=mutation.mode_generation)
        if mutation.mode in {mode.value for mode in EditMode}:
            mode = EditMode(mutation.mode)
            edit_tool: BaseTool[Deps, Any, Any] = EDIT_MODE_TOOLS[mode](
                provider=self._provider,
                mutation=mutation,
                presentation=capture_source_presentation(mutation.mode, mutation.mode_generation),
                **self._tool_text[mode],
            )
        else:
            edit_tool = self._bind_custom_tool(mutation.mode, selection)
        return BoundWorkspaceToolset(owner=self, tools=(edit_tool,))

    def _bind_custom_tool(
        self,
        mode: str,
        selection: EditModeSelection,
    ) -> BaseTool[Deps, Any, Any]:
        provider = self._mode_providers.get(mode)
        if provider is None:
            raise ValueError(f'Workspace edit mode provider is unavailable: {mode}')
        tool = provider.bind(self._workspace, selection)
        if not tool.approval.required:
            raise ValueError(f'Workspace edit mode must require approval: {mode}')
        return cast(BaseTool[Deps, Any, Any], tool)
