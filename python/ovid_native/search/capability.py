from dataclasses import dataclass, field
from typing import Any

from ovid_core.artifacts import ArtifactStore
from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.tools.base import BaseTool

from ovid_native.search.tools import SEARCH_TOOL_INSTRUCTIONS, GlobTool, GrepTool, SearchSourceToolset
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation


@dataclass(frozen=True, slots=True, kw_only=True)
class SearchCapability[Deps](WorkspaceToolCapability[Deps]):
    id: str = field(default='ovid_native.search', init=False)
    description: str = field(
        default='Fast workspace path discovery and bounded text search',
        init=False,
    )
    defer_loading: bool = False
    artifacts: ArtifactStore | None = None

    @classmethod
    def get_serialization_name(cls) -> str:
        return 'ovid_native.search'

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset((WorkspaceOperation.FILES, WorkspaceOperation.OBSERVATIONS, WorkspaceOperation.SEARCH))

    def _get_tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        return ((GlobTool, GrepTool),)

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        return CapabilityContributions(
            instructions=(self.instructions or SEARCH_TOOL_INSTRUCTIONS,),
            tools=(GlobTool(provider=session.search, **self._build_tool_text(GlobTool)),),
            toolsets=(
                self._create_source_toolset(
                    SearchSourceToolset,
                    provider=session.search,
                    session=session,
                    tools=(GrepTool,),
                    artifacts=self.artifacts,
                ),
            ),
        )
