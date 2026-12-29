from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Self, get_protocol_members

from ovid_native.ast.models import AstLimits
from ovid_native.files.edit_modes import EditMode, EditModeId, EditModeProvider
from ovid_native.files.policy import EditPolicy
from ovid_native.workspace._extension_registry import validate_edit_mode_providers
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.extensions import WorkspaceExtensionFactory
from ovid_native.workspace.models import (
    WorkspaceAstProvider,
    WorkspaceCommandJobsProvider,
    WorkspaceCommandProvider,
    WorkspaceFffProvider,
    WorkspaceFilesProvider,
    WorkspaceSearchProvider,
    WorkspaceViewProvider,
)
from ovid_native.workspace.observations import WorkspaceObservationStore
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.policy import WorkspacePolicy
from ovid_native.workspace.service import NativeWorkspaceSession
from ovid_native.workspace.views import NativeViewAstProvider, NativeViewFffProvider, NativeViewSearchProvider


class WorkspaceSessionBuilder:
    def __init__(
        self,
        *,
        root: Path | None = None,
        edit_mode: EditMode | EditModeId | str = EditMode.HASHLINE,
        policy: WorkspacePolicy | None = None,
        edit_policy: EditPolicy | None = None,
    ) -> None:
        self._root = root
        self._edit_mode = edit_mode
        self._policy = policy
        self._edit_policy = edit_policy
        self._ast_limits = AstLimits()
        self._files_provider: WorkspaceFilesProvider | None = None
        self._command_provider: WorkspaceCommandProvider | None = None
        self._command_jobs_provider: WorkspaceCommandJobsProvider | None = None
        self._search_provider: WorkspaceSearchProvider | None = None
        self._ast_provider: WorkspaceAstProvider | None = None
        self._fff_provider: WorkspaceFffProvider | None = None
        self._view_provider: WorkspaceViewProvider | None = None
        self._observation_store: WorkspaceObservationStore | None = None
        self._native_selected: set[str] = set()
        self._selected: set[str] = set()
        self._edit_mode_providers: tuple[EditModeProvider, ...] = ()
        self._extensions: list[WorkspaceExtensionFactory] = []
        self._state_dir: Path | None = None
        self._enabled_operations: frozenset[WorkspaceOperation] | None = None
        self._built = False

    @classmethod
    def create_native(
        cls,
        *,
        root: Path,
        edit_mode: EditMode | EditModeId | str = EditMode.APPLY_PATCH,
        policy: WorkspacePolicy | None = None,
        edit_policy: EditPolicy | None = None,
        ast_limits: AstLimits | None = None,
        state_dir: Path | None = None,
        enabled_operations: frozenset[WorkspaceOperation] | None = None,
    ) -> Self:
        builder = cls(root=root, edit_mode=edit_mode, policy=policy, edit_policy=edit_policy)
        builder._ast_limits = ast_limits if ast_limits is not None else AstLimits()
        builder._state_dir = state_dir
        builder._enabled_operations = enabled_operations
        return builder

    def with_command_provider(self, provider: WorkspaceCommandProvider) -> Self:
        self._command_provider = self._select_provider(provider, WorkspaceCommandProvider, operation='command')
        return self

    def with_command_jobs_provider(self, provider: WorkspaceCommandJobsProvider) -> Self:
        self._command_jobs_provider = self._select_provider(
            provider, WorkspaceCommandJobsProvider, operation='command_jobs'
        )
        return self

    def with_files_provider(self, provider: WorkspaceFilesProvider) -> Self:
        self._files_provider = self._select_provider(provider, WorkspaceFilesProvider, operation='files')
        return self

    def with_search_provider(self, provider: WorkspaceSearchProvider) -> Self:
        self._search_provider = self._select_provider(provider, WorkspaceSearchProvider, operation='search')
        return self

    def with_ast_provider(self, provider: WorkspaceAstProvider) -> Self:
        self._ast_provider = self._select_provider(provider, WorkspaceAstProvider, operation='ast')
        return self

    def with_fff_provider(self, provider: WorkspaceFffProvider) -> Self:
        self._fff_provider = self._select_provider(provider, WorkspaceFffProvider, operation='fff')
        return self

    def with_view_provider(self, provider: WorkspaceViewProvider) -> Self:
        self._view_provider = self._select_provider(provider, WorkspaceViewProvider, operation='view')
        return self

    def with_observation_store(self, store: WorkspaceObservationStore) -> Self:
        self._observation_store = self._select_provider(store, WorkspaceObservationStore, operation='observations')
        return self

    def with_native_search(self) -> Self:
        self._select('search')
        self._native_selected.add('search')
        return self

    def with_native_ast(self, *, limits: AstLimits | None = None) -> Self:
        self._select('ast')
        self._native_selected.add('ast')
        if limits is not None:
            self._ast_limits = limits
        return self

    def with_native_fff(self) -> Self:
        self._select('fff')
        self._native_selected.add('fff')
        return self

    def with_edit_mode(self, mode: EditMode | EditModeId | str) -> Self:
        self._edit_mode = mode
        return self

    def with_edit_mode_provider(self, provider: EditModeProvider) -> Self:
        self._edit_mode_providers = validate_edit_mode_providers((*self._edit_mode_providers, provider))
        return self

    def with_extension(self, factory: WorkspaceExtensionFactory) -> Self:
        self._extensions.append(factory)
        return self

    def build(self) -> NativeWorkspaceSession:
        if self._built:
            raise WorkspaceConfigurationError('Workspace builder has already built a session')
        self._built = True
        search, ast, fff = self._resolve_selected_providers()
        rootless = self._root is None
        root, cleanup = self._resolve_control_root()
        return NativeWorkspaceSession(
            root=root,
            files_provider=self._files_provider,
            command_provider=self._command_provider,
            command_jobs_provider=self._command_jobs_provider,
            search_provider=search,
            ast_provider=ast,
            fff_provider=fff,
            ast_limits=self._ast_limits,
            view_provider=self._view_provider,
            observation_store=self._observation_store,
            edit_mode=self._edit_mode,
            edit_mode_providers=self._edit_mode_providers,
            policy=self._policy,
            edit_policy=self._edit_policy,
            cleanup=cleanup,
            enabled_operations=self._get_rootless_operations() if rootless else self._enabled_operations,
            state_dir=self._state_dir,
            rootless=rootless,
            extensions=tuple(self._extensions),
        )

    def _resolve_control_root(self) -> tuple[Path, Callable[[], None] | None]:
        if self._root is not None:
            return self._root, None
        if not self._selected:
            raise WorkspaceConfigurationError('Rootless workspace requires explicit providers')
        if 'files' in self._selected and 'observations' not in self._selected:
            raise WorkspaceConfigurationError('Rootless files require an explicit observation store')
        temporary = TemporaryDirectory(prefix='ovid-native-workspace-')
        return Path(temporary.name), temporary.cleanup

    def _get_rootless_operations(self) -> frozenset[WorkspaceOperation]:
        operations = {WorkspaceOperation(operation) for operation in self._selected}
        if WorkspaceOperation.FILES in operations:
            operations.add(WorkspaceOperation.CHANGE_EVENTS)
        return frozenset(operations)

    def _resolve_selected_providers(
        self,
    ) -> tuple[WorkspaceSearchProvider | None, WorkspaceAstProvider | None, WorkspaceFffProvider | None]:
        search = self._search_provider
        ast = self._ast_provider
        fff = self._fff_provider
        if self._view_provider is not None:
            if 'search' in self._native_selected:
                search = NativeViewSearchProvider(self._view_provider)
            if 'ast' in self._native_selected:
                if self._files_provider is None:
                    raise WorkspaceConfigurationError('View-backed native AST requires an explicit files provider')
                ast = NativeViewAstProvider(self._view_provider, self._files_provider, limits=self._ast_limits)
            if 'fff' in self._native_selected:
                fff = NativeViewFffProvider(self._view_provider)
        return search, ast, fff

    def _select_provider[Provider](self, provider: Provider, protocol: type[Any], *, operation: str) -> Provider:
        self._select(operation)
        members = get_protocol_members(protocol)
        methods = [name for name in vars(protocol) if name in members]
        missing = [name for name in methods if not callable(getattr(provider, name, None))]
        if missing:
            names = ', '.join(missing)
            raise WorkspaceConfigurationError(f'{operation.upper()} provider is missing required operations: {names}')
        return provider

    def _select(self, operation: str) -> None:
        if operation in self._selected:
            raise WorkspaceConfigurationError(f'{operation.upper()} provider is already selected')
        self._selected.add(operation)
