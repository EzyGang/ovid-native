from dataclasses import dataclass, field
from typing import Any

from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.tools.base import BaseTool

from ovid_native.documents.extension import DocumentsExtension
from ovid_native.documents.tools import DOCUMENTS_TOOL_INSTRUCTIONS, ExtractTool, InspectTool, ReadTableTool
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentsCapability[Deps](WorkspaceToolCapability[Deps]):
    """Read-only document tools. The workspace session must register `documents_extension`."""

    id: str = field(default='ovid_native.documents', init=False)
    description: str = field(
        default='Bounded read-only inspection of binary, document and table files',
        init=False,
    )
    defer_loading: bool = False

    @classmethod
    def serialization_name(cls) -> str:
        return 'ovid_native.documents'

    def _required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset((WorkspaceOperation.CHANGE_EVENTS,))

    def _required_features(self) -> frozenset[str]:
        return frozenset(operation.value for operation in self._required_operations()) | {DocumentsExtension.id}

    def _tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        return ((InspectTool, ExtractTool, ReadTableTool),)

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        engine = session.extension(DocumentsExtension.id, DocumentsExtension).engine
        return CapabilityContributions(
            instructions=(self.instructions or DOCUMENTS_TOOL_INSTRUCTIONS,),
            tools=tuple(
                tool(engine=engine, **self._tool_text(tool)) for tool in (InspectTool, ExtractTool, ReadTableTool)
            ),
        )
