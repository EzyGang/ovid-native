import asyncio
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ovid_native import _native
from ovid_native.ast.engine import AstEngine
from ovid_native.ast.models import AstLimits
from ovid_native.command.engine import CommandEngine
from ovid_native.fff.engine import FffEngine
from ovid_native.files.edit_modes import EditMode, EditModeId, EditModeProvider
from ovid_native.files.engine import WorkspaceFilesEngine
from ovid_native.files.policy import EditPolicy
from ovid_native.files.state import FilesState
from ovid_native.search.engine import SearchEngine
from ovid_native.workspace.errors import WorkspaceConfigurationError, WorkspaceOperationUnavailableError
from ovid_native.workspace.extensions import WorkspaceExtension, WorkspaceExtensionFactory
from ovid_native.workspace.models import (
    WorkspaceAstProvider,
    WorkspaceCommandJobsProvider,
    WorkspaceCommandProvider,
    WorkspaceFffProvider,
    WorkspaceFilesProvider,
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
        files_state: FilesState | None,
        observation_store: WorkspaceObservationStore | None,
    ) -> None:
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
            self.search = SearchEngine._from_workspace(identity.workspace)

        self.ast = overrides.ast
        if self.ast is None and WorkspaceOperation.AST in operations:
            self.ast = AstEngine._from_workspace(
                identity.workspace, session_id=identity.session_id.root, limits=ast_limits
            )
        if isinstance(self.ast, NativeViewAstProvider) and files_state is not None:
            self.ast.bind_edit_mode(files_state.edit_mode)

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


class NativeWorkspaceExtensions:
    def __init__(self, operations: frozenset[WorkspaceOperation]) -> None:
        self._operations = frozenset(operation.value for operation in operations)
        self._extensions: dict[str, WorkspaceExtension] = {}
        self._created: list[WorkspaceExtension] = []

    @property
    def features(self) -> frozenset[str]:
        return self._operations.union(self._extensions)

    def register(
        self,
        session: WorkspaceSession,
        factories: Sequence[WorkspaceExtensionFactory],
        edit_mode_providers: Sequence[EditModeProvider],
    ) -> None:
        try:
            for factory in factories:
                extension = factory(session)
                self._created.append(extension)
                if extension.id in self._extensions:
                    raise WorkspaceConfigurationError(f'Duplicate workspace extension: {extension.id}')
                try:
                    EditModeId(extension.id)
                except ValueError as error:
                    raise WorkspaceConfigurationError(
                        f'Workspace extension IDs must be globally namespaced: {extension.id}'
                    ) from error
                self._extensions[extension.id] = extension
            require_edit_mode_features(edit_mode_providers, self.features)
        except Exception as error:
            # The constructor is synchronous and can run inside an event loop. A worker thread runs the async close.
            with ThreadPoolExecutor(max_workers=1) as executor:
                failure = executor.submit(asyncio.run, session.close()).exception()
            if failure is not None:
                error.add_note(f'Workspace cleanup failed: {failure}')
            raise

    def get[Extension](self, extension_id: str, type_: type[Extension]) -> Extension:
        extension = self._extensions.get(extension_id)
        if extension is None:
            raise WorkspaceOperationUnavailableError(f'Workspace extension is not registered: {extension_id}')
        if not isinstance(extension, type_):
            raise WorkspaceConfigurationError(f'Workspace extension {extension_id} is not a {type_.__qualname__}')
        return extension

    async def close(self) -> None:
        failure: Exception | None = None
        for extension in reversed(self._created):
            try:
                await extension.close()
            except Exception as error:
                failure = failure or error
        if failure is not None:
            raise failure


def validate_edit_mode_providers(providers: Sequence[EditModeProvider]) -> tuple[EditModeProvider, ...]:
    provider_by_id: dict[str, EditModeProvider] = {}
    for provider in providers:
        if provider.id in provider_by_id:
            raise WorkspaceConfigurationError(f'Duplicate workspace edit mode provider: {provider.id}')
        try:
            EditModeId(provider.id)
        except ValueError as error:
            raise WorkspaceConfigurationError(str(error)) from error
        required = provider.required_operations
        if not isinstance(required, frozenset) or any(not isinstance(item, str) for item in required):
            raise WorkspaceConfigurationError(
                f'Workspace edit mode provider has invalid required operations: {provider.id}'
            )
        provider_by_id[provider.id] = provider
    return tuple(provider_by_id.values())


def require_edit_mode_features(providers: Sequence[EditModeProvider], features: frozenset[str]) -> None:
    for provider in providers:
        missing = provider.required_operations - features
        if missing:
            names = ', '.join(sorted(missing))
            raise WorkspaceConfigurationError(
                f'Workspace edit mode provider requires unavailable operations: {provider.id}: {names}'
            )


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
