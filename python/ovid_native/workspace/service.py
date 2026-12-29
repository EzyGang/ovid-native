import asyncio
import secrets
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Self

from ovid_core.services import AgentServiceBinding

from ovid_native import _native
from ovid_native.ast.models import AstLimits
from ovid_native.command.engine import reap_orphans
from ovid_native.command.models import WorkspaceReapReport
from ovid_native.files.edit_modes import EditMode, EditModeId, EditModeProvider, EditModeState
from ovid_native.files.policy import EditPolicy, EditPolicyState
from ovid_native.files.state import FilesState
from ovid_native.workspace._extension_registry import NativeWorkspaceExtensions, validate_edit_mode_providers
from ovid_native.workspace._native_workspace import create_native_workspace
from ovid_native.workspace._services import NativeWorkspaceServices, WorkspaceProviderOverrides
from ovid_native.workspace.errors import (
    WorkspaceClosedError,
    WorkspaceConfigurationError,
    WorkspaceOperationUnavailableError,
)
from ovid_native.workspace.extensions import ExtensionWorkspace, WorkspaceExtensionFactory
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
    WorkspaceChangeEvents,
    WorkspaceObservationService,
    WorkspaceObservationStore,
)
from ovid_native.workspace.operations import WorkspaceOperation, create_workspace_ref
from ovid_native.workspace.policy import WorkspacePolicy, WorkspacePolicyState


def create_workspace_binding(
    session: WorkspaceSession, *, name: str = 'default'
) -> AgentServiceBinding[WorkspaceSession]:
    return AgentServiceBinding(
        ref=create_workspace_ref(name),
        value=session,
        provider=type(session).__qualname__,
        features=session.features,
        identity=session.id.root,
    )


class NativeWorkspaceSession:
    def __init__(
        self,
        *,
        root: Path,
        files_provider: WorkspaceFilesProvider | None = None,
        command_provider: WorkspaceCommandProvider | None = None,
        command_jobs_provider: WorkspaceCommandJobsProvider | None = None,
        search_provider: WorkspaceSearchProvider | None = None,
        ast_provider: WorkspaceAstProvider | None = None,
        ast_limits: AstLimits | None = None,
        fff_provider: WorkspaceFffProvider | None = None,
        view_provider: WorkspaceViewProvider | None = None,
        observation_store: WorkspaceObservationStore | None = None,
        edit_mode: EditMode | EditModeId | str = EditMode.APPLY_PATCH,
        edit_mode_providers: Sequence[EditModeProvider] = (),
        policy: WorkspacePolicy | None = None,
        edit_policy: EditPolicy | None = None,
        cleanup: Callable[[], None] | None = None,
        enabled_operations: frozenset[WorkspaceOperation] | None = None,
        state_dir: Path | None = None,
        rootless: bool = False,
        extensions: Sequence[WorkspaceExtensionFactory] = (),
    ) -> None:
        defaults = WorkspaceOperation.get_native_defaults(has_view=view_provider is not None)
        self._operations = defaults if enabled_operations is None else enabled_operations
        providers = validate_edit_mode_providers(edit_mode_providers)

        self._native = create_native_workspace(root, error=WorkspaceConfigurationError, state_dir=state_dir)
        resolved_root = root.resolve(strict=True)
        self._root = None if rootless else resolved_root

        self._id = WorkspaceSessionId(secrets.token_urlsafe(24))
        self._change_events = NativeWorkspaceChangeEvents(session_id=self._id)
        self._policy = WorkspacePolicyState(self._native)
        if policy is not None:
            self._policy.set(policy)
        self._files = (
            FilesState(self._native, providers=providers, edit_mode=edit_mode, edit_policy=edit_policy)
            if WorkspaceOperation.FILES in self._operations
            else None
        )
        overrides = WorkspaceProviderOverrides(
            files=files_provider,
            command=command_provider,
            command_jobs=command_jobs_provider,
            search=search_provider,
            ast=ast_provider,
            fff=fff_provider,
            view=view_provider,
        )
        self._services = NativeWorkspaceServices(
            workspace=self._native,
            root=resolved_root,
            session_id=self._id,
            change_events=self._change_events,
            operations=self._operations,
            overrides=overrides,
            ast_limits=ast_limits,
            files_state=self._files,
            observation_store=observation_store,
        )

        self._cleanup = cleanup
        self._closed = False
        self._close_lock = asyncio.Lock()
        self._extensions = NativeWorkspaceExtensions(self._operations)
        self._extensions.register(self, factories=extensions, edit_mode_providers=providers)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    @property
    def id(self) -> WorkspaceSessionId:
        return self._id

    @property
    def operations(self) -> frozenset[WorkspaceOperation]:
        return self._operations

    @property
    def features(self) -> frozenset[str]:
        return self._extensions.features

    @property
    def root(self) -> Path | None:
        return self._root

    @property
    def edit_mode(self) -> EditModeState:
        return self._require_service(WorkspaceOperation.FILES, self._files).edit_mode

    @property
    def edit_mode_providers(self) -> tuple[EditModeProvider, ...]:
        return self._require_service(WorkspaceOperation.FILES, self._files).providers

    @property
    def edit_policy(self) -> EditPolicyState:
        return self._require_service(WorkspaceOperation.FILES, self._files).edit_policy

    @property
    def policy(self) -> WorkspacePolicyState:
        return self._require_service(WorkspaceOperation.FILES, self._policy)

    @property
    def command(self) -> WorkspaceCommandProvider:
        return self._require_service(WorkspaceOperation.COMMAND, self._services.command)

    @property
    def command_jobs(self) -> WorkspaceCommandJobsProvider:
        return self._require_service(WorkspaceOperation.COMMAND_JOBS, self._services.command_jobs)

    @property
    def files(self) -> WorkspaceFilesProvider:
        return self._require_service(WorkspaceOperation.FILES, self._services.files)

    @property
    def observations(self) -> WorkspaceObservationService:
        return self._require_service(WorkspaceOperation.OBSERVATIONS, self._services.observations)

    @property
    def change_events(self) -> WorkspaceChangeEvents:
        self._require(WorkspaceOperation.CHANGE_EVENTS)
        return self._change_events

    @property
    def search(self) -> WorkspaceSearchProvider:
        return self._require_service(WorkspaceOperation.SEARCH, self._services.search)

    @property
    def ast(self) -> WorkspaceAstProvider:
        return self._require_service(WorkspaceOperation.AST, self._services.ast)

    @property
    def fff(self) -> WorkspaceFffProvider:
        return self._require_service(WorkspaceOperation.FFF, self._services.fff)

    @property
    def view(self) -> WorkspaceViewProvider:
        return self._require_service(WorkspaceOperation.VIEW, self._services.view)

    def follow_changes(self, source: WorkspaceSession) -> None:
        """Report each change of `source` as an `invalidate` change of this session, until this session closes."""
        self._services.follow_changes(source)

    async def recover(self) -> tuple[WorkspaceRecoveryReport, ...]:
        """Roll back the mutations that a lost process left in the state directory. Call it once at open."""
        return await self._services.recover()

    async def reap_orphans(self) -> WorkspaceReapReport:
        """Stop the recorded processes of dead hosts in the state directory. Call it once at open, after recover()."""
        return await reap_orphans(self._native)

    async def close(self) -> None:
        async with self._close_lock:
            if self._closed:
                return
            self._closed = True
            try:
                try:
                    await self._extensions.close()
                finally:
                    await self._services.close()
            finally:
                if self._files is not None:
                    self._files.close()
                _native.close_workspace(self._native)
                if self._cleanup is not None:
                    self._cleanup()

    def get_extension[Extension](self, extension_id: str, type_: type[Extension]) -> Extension:
        self._require(extension_id)
        return self._extensions.get(extension_id, type_)

    def get_extension_workspace_v1(self) -> ExtensionWorkspace:
        """Return the capsule owner and the change publisher for a Rust extension that uses capsule ABI v1."""
        self._require(WorkspaceOperation.CHANGE_EVENTS)
        return self._services.create_extension_workspace(rootless=self._root is None)

    def _require_service[Service](self, operation: WorkspaceOperation, service: Service | None) -> Service:
        self._require(operation)
        assert service is not None
        return service

    def _require(self, feature: str) -> None:
        if self._closed or _native.is_workspace_closed(self._native):
            raise WorkspaceClosedError('Workspace session is closed')
        if feature not in self.features:
            raise WorkspaceOperationUnavailableError(f'Workspace operation is unavailable: {feature}')
