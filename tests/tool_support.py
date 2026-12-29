from typing import Any

from ovid_native.files import EditMode, EditModeToolset
from ovid_native.workspace.evidence import WorkspaceSourcePresenter, capture_source_presentation
from ovid_native.workspace.service import NativeWorkspaceSession
from ovid_native.workspace.toolsets import WorkspaceSourceTool, WorkspaceSourceToolset


def create_edit_toolset(workspace: NativeWorkspaceSession) -> EditModeToolset[None]:
    return EditModeToolset[None](
        provider=workspace.files,
        state=workspace.edit_mode,
        workspace=workspace,
        mode_providers=(),
        tool_text={mode: {} for mode in EditMode},
    )


def create_presenter(workspace: NativeWorkspaceSession) -> WorkspaceSourcePresenter:
    """Build a presenter for the current edit mode of `workspace`."""
    selection = workspace.edit_mode.current
    return WorkspaceSourcePresenter(
        observations=workspace.observations,
        presentation=capture_source_presentation(selection.mode, selection.generation),
    )


def create_source_toolset[Provider](
    toolset: type[WorkspaceSourceToolset[Any, Provider]],
    workspace: NativeWorkspaceSession,
    provider: Provider,
    *tools: type[WorkspaceSourceTool[Any, Provider, Any, Any]],
) -> WorkspaceSourceToolset[None, Provider]:
    return toolset(
        provider=provider,
        state=workspace.edit_mode,
        observations=workspace.observations,
        tools={tool: {} for tool in tools},
    )
