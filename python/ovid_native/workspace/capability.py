import re
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Self

from ovid_core.capabilities.base import BaseCapability, CapabilityContributions
from ovid_core.services import AgentServiceRequirement, AgentServices
from ovid_core.tools.base import BaseTool

from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WORKSPACE_SERVICE_KEY, WorkspaceOperation, workspace_ref
from ovid_native.workspace.toolsets import ToolText, WorkspaceSourceTool, WorkspaceSourceToolset


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceCapability[Deps](BaseCapability[Deps], ABC):
    workspace: str = 'default'
    contributions: CapabilityContributions[Deps] = field(init=False, repr=False)
    requirements: tuple[AgentServiceRequirement, ...] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, 'contributions', CapabilityContributions())
        object.__setattr__(
            self,
            'requirements',
            (
                AgentServiceRequirement(
                    service_id=WORKSPACE_SERVICE_KEY.id,
                    api_version=WORKSPACE_SERVICE_KEY.api_version,
                    name=self.workspace,
                    required_features=self._required_features(),
                ),
            ),
        )

    def bind(self, services: AgentServices) -> Self:
        super().bind(services)
        session = services.resolve(workspace_ref(self.workspace))
        bound = replace(self)
        object.__setattr__(bound, 'contributions', self._contribute(session))
        return bound

    def _required_features(self) -> frozenset[str]:
        return frozenset(operation.value for operation in self._required_operations())

    @abstractmethod
    def _required_operations(self) -> frozenset[WorkspaceOperation]: ...

    @abstractmethod
    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceToolCapability[Deps](WorkspaceCapability[Deps], ABC):
    wire_names: Mapping[str, str] = field(default_factory=dict)
    descriptions: Mapping[str, str] = field(default_factory=dict)
    instructions: str | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        groups = self._tool_groups()
        tools = {self._tool_key(tool): tool for group in groups for tool in group}
        unknown = sorted((self.wire_names.keys() | self.descriptions.keys()) - tools.keys())
        if unknown:
            raise WorkspaceConfigurationError(f'{self.id} has no enabled tool named {", ".join(unknown)}')
        invalid = sorted(name for name in self.wire_names.values() if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name))
        if invalid:
            raise WorkspaceConfigurationError(f'{self.id} wire names are invalid: {", ".join(invalid)}')
        if not all(self.descriptions.values()) or self.instructions == '':
            raise WorkspaceConfigurationError(f'{self.id} descriptions and instructions must not be empty')
        for group in groups:
            names = [self._wire_name(tool) for tool in group]
            if len(set(names)) < len(names):
                raise WorkspaceConfigurationError(f'{self.id} tools share a wire name: {", ".join(sorted(names))}')

    @abstractmethod
    def _tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        """Return each set of tools that the model can see in one step."""

    def _tool_key(self, tool: type[BaseTool[Any, Any, Any]]) -> str:
        return tool.id.removeprefix(f'{self.id}.')

    def _wire_name(self, tool: type[BaseTool[Any, Any, Any]]) -> str:
        return self.wire_names.get(self._tool_key(tool), tool.presentation.wire_name or tool.id)

    def _tool_text(self, tool: type[BaseTool[Any, Any, Any]]) -> ToolText:
        key = self._tool_key(tool)
        return ToolText(wire_name=self.wire_names.get(key), description=self.descriptions.get(key))

    def _source_toolset[Provider](
        self,
        toolset: type[WorkspaceSourceToolset[Deps, Provider]],
        *,
        provider: Provider,
        session: WorkspaceSession,
        tools: Sequence[type[WorkspaceSourceTool[Any, Provider, Any, Any]]],
    ) -> WorkspaceSourceToolset[Deps, Provider]:
        return toolset(
            provider=provider,
            state=session.edit_mode,
            observations=session.observations,
            tools={tool: self._tool_text(tool) for tool in tools},
        )
