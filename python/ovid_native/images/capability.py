from dataclasses import dataclass, field
from typing import Any

from ovid_core.agents import OvidAgent
from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.read import ResourceLimits
from ovid_core.tools.base import BaseTool

from ovid_native.images.tool import ViewImageTool
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation


@dataclass(frozen=True, slots=True, kw_only=True)
class ViewImageCapability[Deps](WorkspaceToolCapability[Deps]):
    """Let `agent`, whose model reads images, answer questions of a model that cannot read them.

    `model` is the name of the vision model in the result metadata, for a user interface.
    """

    agent: OvidAgent[None, str]
    model: str
    max_bytes: int = ResourceLimits().file_bytes
    id: str = field(default='ovid_native.images', init=False)
    description: str = field(default='Questions about image files for a vision model', init=False)

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset((WorkspaceOperation.FILES,))

    def _get_tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        return ((ViewImageTool,),)

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        tool = ViewImageTool[Deps](
            files=session.files,
            agent=self.agent,
            model=self.model,
            max_bytes=self.max_bytes,
            **self._build_tool_text(ViewImageTool),
        )
        return CapabilityContributions(
            instructions=() if self.instructions is None else (self.instructions,), tools=(tool,)
        )
