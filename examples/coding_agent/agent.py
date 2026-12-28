import os
from dataclasses import replace
from pathlib import Path

from ovid_core.agents import AgentDefinition, AgentFactory, OvidAgent
from ovid_core.capabilities import AskUserCapability
from ovid_core.child_runs import BackgroundChildRuns, ChildProfile, ChildRunCapability
from ovid_core.compaction import CompactionCapability
from ovid_core.permissions import ApprovalMode, PermissionPolicy, PermissionRule
from ovid_core.read import ReadCapability
from ovid_core.redaction import SecretRedactor
from ovid_core.routing import ModelRef
from ovid_core.services import AgentServices

from coding_agent.project import build_project_context
from ovid_native.files import WorkspaceFileReadsCapability, WorkspaceFilesCapability
from ovid_native.files.file_use import collect_file_use
from ovid_native.search import SearchCapability
from ovid_native.shell.capability import ShellCapability
from ovid_native.shell.jobs import ShellJobs
from ovid_native.shell.jobs_capability import ShellJobsCapability
from ovid_native.snapshots.hook import SnapshotHook
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


async def build_agent(
    factory: AgentFactory,
    *,
    root: Path,
    workspace: NativeWorkspaceSession,
    undo_hook: SnapshotHook[None],
    jobs: ShellJobs,
    background: BackgroundChildRuns,
    mode: ApprovalMode,
) -> OvidAgent[None, str]:
    shared = AgentDefinition[None, str](
        model=ModelRef(name='main'),
        deps_type=type(None),
        output_type=str,
        instructions=await build_project_context(root),
        permissions=build_permissions(root, mode),
        services=AgentServices((create_workspace_binding(workspace),)),
        redactor=SecretRedactor.from_environment(os.environ),
    )
    explorer = await build_explorer(factory, shared)

    return await factory.build(
        replace(
            shared,
            instructions=('You are a coding agent. Run the tests of the project after a change.', *shared.instructions),
            capabilities=(
                ReadCapability(),
                SearchCapability(),
                WorkspaceFilesCapability(),
                AskUserCapability(),
                ShellCapability(),
                ShellJobsCapability(jobs=jobs),
                ChildRunCapability(profiles=(explorer,), background=background),
                CompactionCapability(
                    trigger_ratio=0.8,
                    keep_tokens=20_000,
                    summary_augmenters=(lambda messages: collect_file_use(messages).render(),),
                ),
            ),
            hooks=(undo_hook,),
        )
    )


def build_permissions(root: Path, mode: ApprovalMode) -> PermissionPolicy:
    return PermissionPolicy(
        workspace=root,
        mode=mode,
        rules=(
            PermissionRule(tool='shell', match='git push*', verdict='deny'),
            PermissionRule(tool='shell', match='git status*', verdict='allow'),
            PermissionRule(path='docs/**', verdict='allow'),
        ),
        rule_names={'shell_start': 'shell'},
        restricted_folders=('~/.ssh', '~/.aws'),
    )


async def build_explorer(factory: AgentFactory, shared: AgentDefinition[None, str]) -> ChildProfile[None]:
    explorer = replace(
        shared,
        model=ModelRef(name='explorer'),
        instructions=('Find the answer in the files of the project. You cannot change files.', *shared.instructions),
        capabilities=(ReadCapability(), SearchCapability(), WorkspaceFileReadsCapability()),
    )
    return ChildProfile(
        name='explorer', description='Answers a question about the code.', agent=await factory.build(explorer)
    )
