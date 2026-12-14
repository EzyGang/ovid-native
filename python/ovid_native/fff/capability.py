from dataclasses import dataclass, field
from typing import Any

from ovid_core.artifacts import ArtifactStore
from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.tools.base import BaseTool

from ovid_native.fff.errors import FffConfigurationError
from ovid_native.fff.tools import FffFindTool, FffGlobTool, FffGrepTool, FffMultiGrepTool, FffSourceToolset
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.models import WorkspaceFffProvider, WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.toolsets import WorkspaceSourceTool


@dataclass(frozen=True, slots=True, kw_only=True)
class FffCapability[Deps](WorkspaceToolCapability[Deps]):
    include_glob: bool = False
    include_find_files: bool = True
    include_grep: bool = True
    include_multi_grep: bool = True
    artifacts: ArtifactStore | None = None
    id: str = field(default='ovid_native.fff', init=False)
    description: str = field(default='Warm typo-resistant path and content search', init=False)
    defer_loading: bool = True

    @classmethod
    def get_serialization_name(cls) -> str:
        return 'ovid_native.fff'

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        if not any((self.include_glob, self.include_find_files, self.include_grep, self.include_multi_grep)):
            raise FffConfigurationError('at least one FFF tool must be enabled')

        operations: set[WorkspaceOperation] = set()
        if any((self.include_find_files, self.include_grep, self.include_multi_grep)):
            operations.add(WorkspaceOperation.FFF)
        if self.include_glob:
            operations.add(WorkspaceOperation.SEARCH)
        if self.include_grep or self.include_multi_grep:
            operations.update((WorkspaceOperation.FILES, WorkspaceOperation.OBSERVATIONS))
        return frozenset(operations)

    def _get_tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        enabled = (
            (self.include_glob, FffGlobTool),
            (self.include_find_files, FffFindTool),
            (self.include_grep, FffGrepTool),
            (self.include_multi_grep, FffMultiGrepTool),
        )
        return (tuple(tool for included, tool in enabled if included),)

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        tools: list[BaseTool[Deps, Any, Any]] = []
        if self.include_glob:
            tools.append(FffGlobTool(provider=session.search, **self._build_tool_text(FffGlobTool)))
        if self.include_find_files:
            tools.append(FffFindTool(provider=session.fff, **self._build_tool_text(FffFindTool)))
        source_tools: tuple[type[WorkspaceSourceTool[Any, WorkspaceFffProvider, Any, Any]], ...] = tuple(
            tool
            for included, tool in ((self.include_grep, FffGrepTool), (self.include_multi_grep, FffMultiGrepTool))
            if included
        )

        return CapabilityContributions(
            instructions=(self.instructions or self._build_default_instructions(),),
            tools=tuple(tools),
            toolsets=(
                self._create_source_toolset(
                    FffSourceToolset,
                    provider=session.fff,
                    session=session,
                    tools=source_tools,
                    artifacts=self.artifacts,
                ),
            )
            if source_tools
            else (),
        )

    def _build_default_instructions(self) -> str:
        instructions: list[str] = []
        if self.include_glob:
            instructions.append(f'Use {self._get_wire_name(FffGlobTool)} for exact path discovery.')
        if self.include_find_files:
            instructions.append(
                f'Use {self._get_wire_name(FffFindTool)} for approximate filenames or paths. Keep queries to one or '
                'two terms.'
            )
        if self.include_grep:
            instructions.append(
                f'Use {self._get_wire_name(FffGrepTool)} for typo-tolerant or repeated indexed content search. '
                'Continue with next_file_offset when present.'
            )
        if self.include_multi_grep:
            instructions.append(
                f'Use {self._get_wire_name(FffMultiGrepTool)} for literal OR searches across naming variants.'
            )
        instructions.append(
            'FFF searches a warm indexed subset and may exclude ignored, binary, or oversized files; empty FFF results '
            'do not prove absence.'
        )
        return ' '.join(instructions)
