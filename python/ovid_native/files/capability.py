from dataclasses import dataclass, field
from typing import Any

from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.tools.base import BaseTool

from ovid_native.files.edit_tools import EDIT_MODE_TOOLS
from ovid_native.files.resources import WorkspaceFileSchemeHandler
from ovid_native.files.tools import FILES_TOOL_INSTRUCTIONS, WriteTool
from ovid_native.files.toolset import EditModeToolset
from ovid_native.workspace.capability import WorkspaceCapability, WorkspaceToolCapability
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceFileReadsCapability[Deps](WorkspaceCapability[Deps]):
    """The `file` scheme of the `read` tool alone. No argument of this class can add a tool that changes a file.

    `only_workspace` refuses each path outside the workspace. Without it, the agent can read each file that the user
    account can read, so set it when somebody else than this user talks to the agent.
    """

    only_workspace: bool = False
    id: str = field(default='ovid_native.file_reads', init=False)
    description: str = field(default='Workspace file reads for the read tool', init=False)

    @classmethod
    def get_serialization_name(cls) -> str:
        return 'ovid_native.file_reads'

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset((WorkspaceOperation.FILES, WorkspaceOperation.OBSERVATIONS))

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        handler = WorkspaceFileSchemeHandler(
            provider=session.files, state=session.edit_mode, only_workspace=self.only_workspace, root=session.root
        )
        return CapabilityContributions(resource_schemes=(handler,))


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceFilesCapability[Deps](WorkspaceToolCapability[Deps]):
    id: str = field(default='ovid_native.files', init=False)
    description: str = field(
        default='Workspace file reads for the read tool and mode-aware file mutation',
        init=False,
    )
    defer_loading: bool = False

    @classmethod
    def get_serialization_name(cls) -> str:
        return 'ovid_native.files'

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset((WorkspaceOperation.FILES, WorkspaceOperation.OBSERVATIONS, WorkspaceOperation.CHANGE_EVENTS))

    def _get_tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        return tuple((WriteTool, edit_tool) for edit_tool in EDIT_MODE_TOOLS.values())

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        provider = session.files
        return CapabilityContributions(
            instructions=(self.instructions or FILES_TOOL_INSTRUCTIONS,),
            tools=(WriteTool(provider=provider, state=session.edit_mode, **self._build_tool_text(WriteTool)),),
            resource_schemes=(WorkspaceFileSchemeHandler(provider=provider, state=session.edit_mode),),
            toolsets=(
                EditModeToolset(
                    provider=provider,
                    state=session.edit_mode,
                    workspace=session,
                    mode_providers=session.edit_mode_providers,
                    tool_text={mode: self._build_tool_text(tool) for mode, tool in EDIT_MODE_TOOLS.items()},
                ),
            ),
        )
