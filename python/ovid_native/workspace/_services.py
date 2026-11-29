from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ovid_native import _native
from ovid_native.ast.engine import AstEngine
from ovid_native.ast.models import AstLimits
from ovid_native.command.engine import CommandEngine
from ovid_native.fff.engine import FffEngine
from ovid_native.files.edit_modes import EditModeId, EditModeProvider, EditModeState
from ovid_native.files.engine import WorkspaceFilesEngine
from ovid_native.search.engine import SearchEngine
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.models import (
    WorkspaceAstProvider,
    WorkspaceCommandJobsProvider,
    WorkspaceCommandProvider,
    WorkspaceFffProvider,
    WorkspaceFilesProvider,
    WorkspaceSearchProvider,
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
from ovid_native.workspace.stores import NativeObservationStore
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
        edit_mode: EditModeState,
        observation_store: WorkspaceObservationStore | None,
    ) -> None:
        self._bind_commands(identity, operations=operations, overrides=overrides)

        self.files = overrides.files
        if self.files is None and WorkspaceOperation.FILES in operations:
            self.files = WorkspaceFilesEngine(
                identity.workspace, session_id=identity.session_id, change_events=identity.change_events
            )

        self.search = overrides.search
        if self.search is None and WorkspaceOperation.SEARCH in operations:
            self.search = SearchEngine._from_workspace(identity.workspace)

        self.ast = overrides.ast
        if self.ast is None and WorkspaceOperation.AST in operations:
            self.ast = AstEngine._from_workspace(
                identity.workspace, session_id=identity.session_id.root, limits=ast_limits
            )
        if isinstance(self.ast, NativeViewAstProvider):
            self.ast.bind_edit_mode(edit_mode)

        self.fff = overrides.fff
        if self.fff is None and WorkspaceOperation.FFF in operations:
            self.fff = FffEngine._from_workspace(identity.workspace, change_events=identity.change_events)
        self.view = overrides.view
        self.observations = self._bind_observations(
            identity, operations=operations, store=observation_store, custom_files=overrides.files is not None
        )

    async def close(self) -> None:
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
            return NativeObservationStore().bind(session_id=identity.session_id, files=self.files)
        return NativeWorkspaceObservationService(identity.workspace, session_id=identity.session_id)


def validate_edit_mode_providers(
    providers: Sequence[EditModeProvider],
    operations: frozenset[WorkspaceOperation],
) -> tuple[EditModeProvider, ...]:
    provider_by_id: dict[str, EditModeProvider] = {}
    for provider in providers:
        if provider.id in provider_by_id:
            raise WorkspaceConfigurationError(f'Duplicate workspace edit mode provider: {provider.id}')
        try:
            EditModeId(provider.id)
        except ValueError as error:
            raise WorkspaceConfigurationError(str(error)) from error
        required = provider.required_operations
        if not isinstance(required, frozenset) or any(not isinstance(item, WorkspaceOperation) for item in required):
            raise WorkspaceConfigurationError(
                f'Workspace edit mode provider has invalid required operations: {provider.id}'
            )
        missing = required - operations
        if missing:
            names = ', '.join(sorted(operation.value for operation in missing))
            raise WorkspaceConfigurationError(
                f'Workspace edit mode provider requires unavailable operations: {provider.id}: {names}'
            )
        provider_by_id[provider.id] = provider
    return tuple(provider_by_id.values())
