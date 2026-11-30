import asyncio
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor

from ovid_native.files.edit_modes import EditModeId, EditModeProvider
from ovid_native.workspace.errors import WorkspaceConfigurationError, WorkspaceOperationUnavailableError
from ovid_native.workspace.extensions import WorkspaceExtension, WorkspaceExtensionFactory
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation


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
