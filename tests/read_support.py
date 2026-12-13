from dataclasses import dataclass
from typing import cast

from ovid_core.read import FormatHandler, ReadArguments, ReadTool, ResourceLimits, ResourceRouter
from ovid_core.runtime.context import RunContext
from ovid_core.runtime.identifiers import ConversationId, RunId
from ovid_core.tools.base import ToolExecutionContext
from ovid_core.tools.models import ToolResult
from pydantic import JsonValue

from ovid_native.files import WorkspaceFileSchemeHandler
from ovid_native.workspace.models import WorkspaceSession


@dataclass(frozen=True, slots=True)
class CoreRead:
    """Read workspace paths through the Ovid Core `read` tool and the native file handler."""

    tool: ReadTool[None]

    async def execute_read(self, path: str, *, offset: int | None = None, limit: int | None = None) -> ToolResult:
        run = RunContext(deps=None, run_id=RunId.new(), conversation_id=ConversationId.new())
        context = ToolExecutionContext(run=run, tool_call_id='read-1')
        return await self.tool.execute(context, ReadArguments(path=path, offset=offset, limit=limit))

    async def __call__(
        self, path: str, *, offset: int | None = None, limit: int | None = None
    ) -> tuple[str, dict[str, JsonValue]]:
        """Return the complete tool output and the handler metadata."""
        result = await self.execute_read(path, offset=offset, limit=limit)
        return str(result.content), cast('dict[str, JsonValue]', result.metadata['resource'])


def create_core_read(
    workspace: WorkspaceSession,
    *,
    formats: tuple[FormatHandler, ...] = (),
    limits: ResourceLimits = ResourceLimits(),
) -> CoreRead:
    handler = WorkspaceFileSchemeHandler(provider=workspace.files, state=workspace.edit_mode)
    return CoreRead(ReadTool[None](ResourceRouter(schemes=(handler,), formats=formats), limits))
