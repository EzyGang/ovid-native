from dataclasses import dataclass, field
from typing import Any

from ovid_core.artifacts import ArtifactStore
from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.tools.base import BaseTool
from ovid_core.tools.models import ToolApproval

from ovid_native.shell.models import ShellEnvironment, ShellLimits
from ovid_native.shell.tool import ShellTool
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation


@dataclass(frozen=True, slots=True, kw_only=True)
class ShellCapability[Deps](WorkspaceToolCapability[Deps]):
    """The `shell` tool, which runs one command and waits for its end.

    With `artifacts`, a long output is saved in full. `saved_notice` tells the model how to read it, and `{address}` in
    the text becomes its address.
    """

    approval: ToolApproval = ToolApproval(required=True, reason='Run a shell command')
    artifacts: ArtifactStore | None = None
    environment: ShellEnvironment = ShellEnvironment()
    limits: ShellLimits = ShellLimits()
    saved_notice: str = (
        "It is saved as {address}. Read a window of it with read(path='{address}', offset=1, limit=200)."
    )
    id: str = field(default='ovid_native.shell', init=False)
    description: str = field(default='Non-interactive workspace command execution', init=False)

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset((WorkspaceOperation.COMMAND,))

    def _get_tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        return ((ShellTool,),)

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        instructions = self.instructions or (
            f'Use {self._get_wire_name(ShellTool)} to run workspace commands, tests, builds, and executable '
            'verification. Use dedicated workspace tools for file reading, creation, and edits. If a search capability '
            'is active, use its tools for repository search instead.'
        )
        tool = ShellTool[Deps](
            provider=session.command,
            root=session.root,
            approval=self.approval,
            artifacts=self.artifacts,
            environment=self.environment,
            limits=self.limits,
            saved_notice=self.saved_notice,
            **self._build_tool_text(ShellTool),
        )
        return CapabilityContributions(instructions=(instructions,), tools=(tool,))
