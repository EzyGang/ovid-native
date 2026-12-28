import os
from pathlib import Path

from ovid_core.agents import AgentDefinition, AgentFactory, OvidAgent
from ovid_core.capabilities import BaseCapability, CapabilityContributions
from ovid_core.child_runs import BackgroundChildRuns, ChildProfile, ChildRunCapability
from ovid_core.compaction import CompactionCapability
from ovid_core.credentials import SECRET_VARIABLES
from ovid_core.hooks import BaseToolHook
from ovid_core.policy import AgentUsageLimits
from ovid_core.read import ReadCapability
from ovid_core.redaction import SecretRedactor
from ovid_core.routing import ModelRef
from ovid_core.services import AgentServices

from coding_agent.project import build_project_context
from coding_agent.shell import ShellTool
from coding_agent.store import SqliteStore
from ovid_native.files import WorkspaceFileReadsCapability, WorkspaceFilesCapability
from ovid_native.files.file_use import collect_file_use
from ovid_native.search import SearchCapability
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


async def build_agent(
    factory: AgentFactory,
    *,
    root: Path,
    workspace: NativeWorkspaceSession,
    store: SqliteStore,
    background: BackgroundChildRuns,
    undo_hook: BaseToolHook[None],
) -> OvidAgent[None, str]:
    """Build the agent. The `write`, `edit` and `shell` tools ask for approval, because each of them declares it."""
    project_context = await build_project_context(root)
    services = AgentServices((create_workspace_binding(workspace),))
    redactor = SecretRedactor((name, os.environ[name]) for name in SECRET_VARIABLES & os.environ.keys())

    explorer = await factory.build(
        AgentDefinition[None, str](
            model=ModelRef(name='explorer'),
            deps_type=type(None),
            output_type=str,
            instructions=('Find the answer in the files of the project. You cannot change files.', *project_context),
            capabilities=(ReadCapability(), SearchCapability(), WorkspaceFileReadsCapability()),
            services=services,
            redactor=redactor,
        )
    )
    profile = ChildProfile(
        name='explorer', description='Answers a question about the code.', agent=explorer, limits=AgentUsageLimits()
    )

    return await factory.build(
        AgentDefinition[None, str](
            model=ModelRef(name='main'),
            deps_type=type(None),
            output_type=str,
            instructions=('You are a coding agent. Run the tests of the project after a change.', *project_context),
            capabilities=(
                ReadCapability(),
                SearchCapability(),
                WorkspaceFilesCapability(),
                BaseCapability(
                    id='shell', contributions=CapabilityContributions(tools=(ShellTool(workspace.command),))
                ),
                ChildRunCapability(profiles=(profile,), store_for=lambda _: store, background=background),
                CompactionCapability(
                    id='compaction',
                    trigger_ratio=0.8,
                    keep_tokens=20_000,
                    summary_augmenters=(lambda messages: collect_file_use(messages).render(),),
                ),
            ),
            hooks=(undo_hook,),
            services=services,
            redactor=redactor,
        )
    )
