from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Self

from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.tools.base import BaseTool
from pydantic import JsonValue, SecretStr

from ovid_native.documents.models import DocumentLimits
from ovid_native.documents.policy import DocumentPolicy
from ovid_native.documents.readers import DocumentReaders
from ovid_native.documents.tools import DOCUMENTS_TOOL_INSTRUCTIONS, ExtractDocumentTool, InspectFileTool, ReadTableTool
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation


@dataclass(frozen=True, slots=True, kw_only=True)
class DocumentsCapability[Deps](WorkspaceToolCapability[Deps]):
    """Read-only document tools for the `DocumentReader` extensions of a rooted workspace session.

    `prefer` maps a format to the ID of the reader that serves it when two readers declare the format.
    """

    id: str = field(default='ovid_native.documents', init=False)
    description: str = field(default='Bounded read-only document reads through the registered readers', init=False)
    defer_loading: bool = False
    prefer: Mapping[str, str] = field(default_factory=dict)
    limits: DocumentLimits = field(default_factory=DocumentLimits)

    @classmethod
    def serialization_name(cls) -> str:
        return 'ovid_native.documents'

    @classmethod
    def from_spec(cls, **args: JsonValue | SecretStr) -> Self:
        limits = DocumentLimits.model_validate(args.pop('limits', {}))
        return replace(super().from_spec(**args), limits=limits)

    def _required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset()

    def _tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        return ((InspectFileTool, ExtractDocumentTool, ReadTableTool),)

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        if session.root is None:
            raise WorkspaceConfigurationError(f'{self.id} requires a workspace session with a root')

        policy = DocumentPolicy(
            root=session.root,
            readers=DocumentReaders.discover(session, self.prefer),
            limits=self.limits,
        )
        return CapabilityContributions(
            instructions=(self.instructions or DOCUMENTS_TOOL_INSTRUCTIONS,),
            tools=tuple(
                tool(policy=policy, **self._tool_text(tool))
                for tool in (InspectFileTool, ExtractDocumentTool, ReadTableTool)
            ),
        )
