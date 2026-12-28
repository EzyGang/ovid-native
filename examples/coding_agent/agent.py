import os
from pathlib import Path

from ovid_core.agents import AgentDefinition, AgentFactory, OvidAgent
from ovid_core.capabilities import AskUserCapability
from ovid_core.child_runs import BackgroundChildRuns, ChildProfile, ChildRunCapability
from ovid_core.compaction import CompactionCapability
from ovid_core.hooks import BaseToolHook
from ovid_core.permissions import ApprovalMode, PermissionPolicy, PermissionRule
from ovid_core.policy import AgentUsageLimits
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
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


RULES = (
    PermissionRule(tool='shell', match='git push*', verdict='deny'),
    PermissionRule(tool='shell', match='git status*', verdict='allow'),
    PermissionRule(path='docs/**', verdict='allow'),
)


async def build_agent(
    factory: AgentFactory,
    *,
    root: Path,
    workspace: NativeWorkspaceSession,
    background: BackgroundChildRuns,
    jobs: ShellJobs,
    undo_hook: BaseToolHook[None],
    mode: ApprovalMode,
) -> OvidAgent[None, str]:
    project_context = await build_project_context(root)
    services = AgentServices((create_workspace_binding(workspace),))
    redactor = SecretRedactor.from_environment(os.environ)
    permissions = PermissionPolicy(
        workspace=root,
        mode=mode,
        rules=RULES,
        rule_names={'shell_start': 'shell'},
        restricted_folders=('~/.ssh', '~/.aws'),
    )

    explorer = await factory.build(
        AgentDefinition[None, str](
            model=ModelRef(name='explorer'),
            deps_type=type(None),
            output_type=str,
            instructions=('Find the answer in the files of the project. You cannot change files.', *project_context),
            capabilities=(ReadCapability(), SearchCapability(), WorkspaceFileReadsCapability()),
            permissions=permissions,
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
                AskUserCapability(),
                SearchCapability(),
                WorkspaceFilesCapability(),
                ShellCapability(),
                ShellJobsCapability(jobs=jobs),
                ChildRunCapability(profiles=(profile,), background=background),
                CompactionCapability(
                    id='compaction',
                    trigger_ratio=0.8,
                    keep_tokens=20_000,
                    summary_augmenters=(lambda messages: collect_file_use(messages).render(),),
                ),
            ),
            hooks=(undo_hook,),
            permissions=permissions,
            services=services,
            redactor=redactor,
        )
    )
