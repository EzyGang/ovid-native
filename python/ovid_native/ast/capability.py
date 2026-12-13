from dataclasses import dataclass, field
from typing import Any

from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.tools.base import BaseTool

from ovid_native.ast.tools import (
    AST_TOOL_INSTRUCTIONS,
    AstEditApplyTool,
    AstEditPreviewTool,
    AstGrepTool,
    AstSourceToolset,
)
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation


@dataclass(frozen=True, slots=True, kw_only=True)
class AstCapability[Deps](WorkspaceToolCapability[Deps]):
    id: str = field(default='ovid_native.ast', init=False)
    description: str = field(
        default='Syntax-aware source search and staged structural rewrites',
        init=False,
    )
    defer_loading: bool = True

    @classmethod
    def get_serialization_name(cls) -> str:
        return 'ovid_native.ast'

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset((WorkspaceOperation.AST, WorkspaceOperation.FILES, WorkspaceOperation.OBSERVATIONS))

    def _get_tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        return ((AstGrepTool, AstEditPreviewTool, AstEditApplyTool),)

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        return CapabilityContributions(
            instructions=(self.instructions or AST_TOOL_INSTRUCTIONS,),
            tools=tuple(
                tool(provider=session.ast, **self._build_tool_text(tool))
                for tool in (AstEditPreviewTool, AstEditApplyTool)
            ),
            toolsets=(
                self._create_source_toolset(
                    AstSourceToolset, provider=session.ast, session=session, tools=(AstGrepTool,)
                ),
            ),
        )
