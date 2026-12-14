import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ovid_core.artifacts import ArtifactStore
from ovid_core.plugins import ServiceCapability
from ovid_core.services import AgentServiceRef
from ovid_core.tools.base import BaseTool

from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation, create_workspace_ref
from ovid_native.workspace.toolsets import ToolText, WorkspaceSourceTool, WorkspaceSourceToolset


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceCapability[Deps](ServiceCapability[Deps, WorkspaceSession], ABC):
    workspace: str = 'default'

    def _get_service_ref(self) -> AgentServiceRef[WorkspaceSession]:
        return create_workspace_ref(self.workspace)

    def _get_required_features(self) -> frozenset[str]:
        return frozenset(operation.value for operation in self._get_required_operations())

    @abstractmethod
    def _get_required_operations(self) -> frozenset[WorkspaceOperation]: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceToolCapability[Deps](WorkspaceCapability[Deps], ABC):
    wire_names: Mapping[str, str] = field(default_factory=dict)
    descriptions: Mapping[str, str] = field(default_factory=dict)
    instructions: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        groups = self._get_tool_groups()
        tools = {self._get_tool_key(tool): tool for group in groups for tool in group}
        unknown = sorted((self.wire_names.keys() | self.descriptions.keys()) - tools.keys())
        if unknown:
            raise WorkspaceConfigurationError(f'{self.id} has no enabled tool named {", ".join(unknown)}')
        invalid = sorted(name for name in self.wire_names.values() if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name))
        if invalid:
            raise WorkspaceConfigurationError(f'{self.id} wire names are invalid: {", ".join(invalid)}')
        if not all(self.descriptions.values()) or self.instructions == '':
            raise WorkspaceConfigurationError(f'{self.id} descriptions and instructions must not be empty')
        for group in groups:
            names = [self._get_wire_name(tool) for tool in group]
            if len(set(names)) < len(names):
                raise WorkspaceConfigurationError(f'{self.id} tools share a wire name: {", ".join(sorted(names))}')

    @abstractmethod
    def _get_tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        """Return each set of tools that the model can see in one step."""

    def _get_tool_key(self, tool: type[BaseTool[Any, Any, Any]]) -> str:
        return tool.id.removeprefix(f'{self.id}.')

    def _get_wire_name(self, tool: type[BaseTool[Any, Any, Any]]) -> str:
        return self.wire_names.get(self._get_tool_key(tool), tool.presentation.wire_name or tool.id)

    def _build_tool_text(self, tool: type[BaseTool[Any, Any, Any]]) -> ToolText:
        key = self._get_tool_key(tool)
        return ToolText(wire_name=self.wire_names.get(key), description=self.descriptions.get(key))

    def _create_source_toolset[Provider](
        self,
        toolset: type[WorkspaceSourceToolset[Deps, Provider]],
        *,
        provider: Provider,
        session: WorkspaceSession,
        tools: Sequence[type[WorkspaceSourceTool[Any, Provider, Any, Any]]],
        artifacts: ArtifactStore | None = None,
    ) -> WorkspaceSourceToolset[Deps, Provider]:
        return toolset(
            provider=provider,
            state=session.edit_mode,
            observations=session.observations,
            tools={tool: self._build_tool_text(tool) for tool in tools},
            artifacts=artifacts,
        )
