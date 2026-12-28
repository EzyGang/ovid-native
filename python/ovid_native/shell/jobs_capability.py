from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.tools.base import BaseTool
from ovid_core.tools.models import ToolApproval

from ovid_native.shell.job_tools import ShellCancelTool, ShellOutputTool, ShellStartTool, ShellStatusTool
from ovid_native.shell.jobs import ShellJobs
from ovid_native.shell.models import OutputLimit, ShellEnvironment, ShellLimits
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation


@dataclass(frozen=True, slots=True, kw_only=True)
class ShellJobsCapability[Deps](WorkspaceToolCapability[Deps]):
    """The tools for background commands. Their names come from `ShellJobs.names`, which its events and errors also use.

    A change of a file that a command made reaches the workspace of the agent when the command ends.
    """

    jobs: ShellJobs
    approval: ToolApproval = ToolApproval(required=True, reason='Run a shell command')
    environment: ShellEnvironment = ShellEnvironment()
    limit: OutputLimit = ShellLimits().saved_output
    max_wait_seconds: int = 3_600
    wire_names: Mapping[str, str] = field(init=False)
    id: str = field(default='ovid_native.shell_jobs', init=False)
    description: str = field(default='Background workspace commands', init=False)

    def __post_init__(self) -> None:
        names = self.jobs.names.model_dump(include={'start', 'status', 'output', 'cancel'})
        object.__setattr__(self, 'wire_names', names)
        super().__post_init__()

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset()

    def _get_tool_groups(self) -> tuple[tuple[type[BaseTool[Any, Any, Any]], ...], ...]:
        return ((ShellStartTool, ShellStatusTool, ShellOutputTool, ShellCancelTool),)

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[Deps]:
        jobs = self.jobs
        session.follow_changes(jobs.workspace)
        return CapabilityContributions(
            instructions=(self.instructions or self._build_default_instructions(),),
            tools=(
                ShellStartTool[Deps](
                    jobs=jobs,
                    approval=self.approval,
                    environment=self.environment,
                    limit=self.limit,
                    max_wait_seconds=self.max_wait_seconds,
                    **self._build_tool_text(ShellStartTool),
                ),
                ShellStatusTool[Deps](jobs=jobs, **self._build_tool_text(ShellStatusTool)),
                ShellOutputTool[Deps](
                    jobs=jobs,
                    limit=self.limit,
                    max_wait_seconds=self.max_wait_seconds,
                    **self._build_tool_text(ShellOutputTool),
                ),
                ShellCancelTool[Deps](jobs=jobs, **self._build_tool_text(ShellCancelTool)),
            ),
        )

    def _build_default_instructions(self) -> str:
        names = self.jobs.names
        return (
            f'Use {names.start} for a command that runs long or does not end by itself, such as a dev server, a watch '
            'command or a long test run. Set its wait_seconds to the time that the command needs, or to 0 for a '
            'command that does not end by itself. The conversation gets a report when a background command ends. Do '
            f'not call {names.status} or {names.output} in a loop to wait for a background command. Continue with '
            f'other work, or end the turn. Use {names.output} with wait_seconds only when the next step needs the '
            f'result. Use {names.cancel} to stop a background command that you do not need.'
        )
