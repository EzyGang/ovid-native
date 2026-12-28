from collections.abc import Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from typing import NamedTuple

from ovid_native import _native
from ovid_native.ast.engine import AstEngine
from ovid_native.ast.models import AstLimits
from ovid_native.command.engine import CommandEngine
from ovid_native.execution import run_native_translated
from ovid_native.fff.engine import FffEngine
from ovid_native.files.edit_modes import EditMode, EditModeId, EditModeProvider
from ovid_native.files.engine import WorkspaceFilesEngine
from ovid_native.files.policy import EditPolicy
from ovid_native.files.state import FilesState
from ovid_native.search.engine import SearchEngine
from ovid_native.workspace.errors import _ERROR_TRANSLATOR, WorkspaceConfigurationError
from ovid_native.workspace.events import WorkspaceChangeEvent, WorkspaceChangeSubscription
from ovid_native.workspace.extensions import ExtensionWorkspace, WorkspaceChangePublisher
from ovid_native.workspace.models import (
    WorkspaceAstProvider,
    WorkspaceCommandJobsProvider,
    WorkspaceCommandProvider,
    WorkspaceFffProvider,
    WorkspaceFilesProvider,
    WorkspaceRecoveryReport,
    WorkspaceSearchProvider,
    WorkspaceSession,
    WorkspaceSessionId,
    WorkspaceViewProvider,
)
from ovid_native.workspace.observations import (
    NativeWorkspaceChangeEvents,
    NativeWorkspaceObservationService,
    WorkspaceObservationService,
    WorkspaceObservationStore,
)
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.policy import WorkspacePolicy, WorkspacePolicyState
from ovid_native.workspace.provider_observations import ProviderWorkspaceObservationService
from ovid_native.workspace.views import NativeViewAstProvider


@dataclass(frozen=True, slots=True)
class WorkspaceProviderOverrides:
    files: WorkspaceFilesProvider | None
    command: WorkspaceCommandProvider | None
    command_jobs: WorkspaceCommandJobsProvider | None
    search: WorkspaceSearchProvider | None
    ast: WorkspaceAstProvider | None
    fff: WorkspaceFffProvider | None
    view: WorkspaceViewProvider | None


class NativeWorkspaceIdentity(NamedTuple):
    workspace: _native.NativeWorkspace
    root: Path
    session_id: WorkspaceSessionId
    change_events: NativeWorkspaceChangeEvents


class NativeWorkspaceServices:
    def __init__(
        self,
        *,
        identity: NativeWorkspaceIdentity,
        operations: frozenset[WorkspaceOperation],
        overrides: WorkspaceProviderOverrides,
        ast_limits: AstLimits | None,
        files_state: FilesState | None,
        observation_store: WorkspaceObservationStore | None,
    ) -> None:
        self._identity = identity
        self._overrides = overrides
        self._followed: dict[str, WorkspaceChangeSubscription] = {}
        self._bind_commands(identity, operations=operations, overrides=overrides)

        self.files = overrides.files
        if self.files is None and files_state is not None:
            self.files = WorkspaceFilesEngine(
                identity.workspace,
                files_state.native,
                session_id=identity.session_id,
                change_events=identity.change_events,
            )

        self.search = overrides.search
        if self.search is None and WorkspaceOperation.SEARCH in operations:
            self.search = SearchEngine._create_from_workspace(identity.workspace)

        self.ast = overrides.ast
        if self.ast is None and WorkspaceOperation.AST in operations:
            self.ast = AstEngine._create_from_workspace(
                identity.workspace, session_id=identity.session_id.root, limits=ast_limits
            )
        if isinstance(self.ast, NativeViewAstProvider) and files_state is not None:
            self.ast.bind_edit_mode(files_state.edit_mode)

        self.fff = overrides.fff
        if self.fff is None and WorkspaceOperation.FFF in operations:
            self.fff = FffEngine._create_from_workspace(identity.workspace, change_events=identity.change_events)
        self.view = overrides.view
        self.observations = self._bind_observations(
            identity, operations=operations, store=observation_store, custom_files=overrides.files is not None
        )

    def create_extension_workspace(self, *, rootless: bool) -> ExtensionWorkspace:
        if rootless:
            raise WorkspaceConfigurationError('Rootless workspace session has no extension workspace')
        if any(getattr(self._overrides, field.name) is not None for field in fields(self._overrides)):
            raise WorkspaceConfigurationError('Workspace session with provider overrides has no extension workspace')
        return ExtensionWorkspace(
            workspace=self._identity.workspace, changes=WorkspaceChangePublisher(self._identity.change_events)
        )

    async def recover(self) -> tuple[WorkspaceRecoveryReport, ...]:
        reports = await run_native_translated(
            lambda: _native.recover_workspace(self._identity.workspace),
            translator=_ERROR_TRANSLATOR,
        )
        return tuple(
            WorkspaceRecoveryReport(mutation_id=mutation_id, restored=tuple(restored), conflicts=tuple(conflicts))
            for mutation_id, restored, conflicts in reports
        )

    def follow_changes(self, source: WorkspaceSession) -> None:
        identity = self._identity
        if source.id == identity.session_id or source.id.root in self._followed:
            return

        def report_change(event: WorkspaceChangeEvent) -> None:
            is_same_path = source.root == identity.root and event.destination is None
            identity.change_events.publish(
                path=event.path if is_same_path else '.',
                operation='invalidate',
                destination=None,
                generation=1,
                # The other session counts its own revisions.
                revision=_native.mark_workspace_changed(identity.workspace),
            )

        self._followed[source.id.root] = source.change_events.subscribe(report_change)

    async def close(self) -> None:
        for subscription in self._followed.values():
            subscription.close()
        try:
            if self._command_engine is not None:
                await self._command_engine.close()
        finally:
            if self.fff is not None:
                await self.fff.close()

    def _bind_commands(
        self,
        identity: NativeWorkspaceIdentity,
        *,
        operations: frozenset[WorkspaceOperation],
        overrides: WorkspaceProviderOverrides,
    ) -> None:
        native = {WorkspaceOperation.COMMAND, WorkspaceOperation.COMMAND_JOBS} & operations
        self._command_engine = (
            CommandEngine(identity.workspace, root=identity.root, change_events=identity.change_events)
            if native
            else None
        )
        self.command: WorkspaceCommandProvider | None = overrides.command
        if self.command is None and WorkspaceOperation.COMMAND in operations:
            self.command = self._command_engine
        self.command_jobs: WorkspaceCommandJobsProvider | None = overrides.command_jobs
        if self.command_jobs is None and WorkspaceOperation.COMMAND_JOBS in operations:
            self.command_jobs = self._command_engine

    def _bind_observations(
        self,
        identity: NativeWorkspaceIdentity,
        *,
        operations: frozenset[WorkspaceOperation],
        store: WorkspaceObservationStore | None,
        custom_files: bool,
    ) -> WorkspaceObservationService | None:
        if WorkspaceOperation.OBSERVATIONS not in operations:
            return None
        if store is not None:
            if self.files is None:
                raise WorkspaceConfigurationError('Workspace observation store requires a files provider')
            return store.bind(session_id=identity.session_id, files=self.files)
        if custom_files:
            assert self.files is not None
            return ProviderWorkspaceObservationService(self.files, session_id=identity.session_id, root=identity.root)
        return NativeWorkspaceObservationService(identity.workspace, session_id=identity.session_id)


def initialize_workspace_state(
    workspace: _native.NativeWorkspace,
    operations: frozenset[WorkspaceOperation],
    providers: Sequence[EditModeProvider],
    *,
    edit_mode: EditMode | EditModeId | str,
    policy: WorkspacePolicy | None,
    edit_policy: EditPolicy | None,
) -> tuple[WorkspacePolicyState, FilesState | None]:
    policy_state = WorkspacePolicyState(workspace)
    if policy is not None:
        policy_state.set(policy)
    if WorkspaceOperation.FILES not in operations:
        return policy_state, None
    return policy_state, FilesState(workspace, providers=providers, edit_mode=edit_mode, edit_policy=edit_policy)
