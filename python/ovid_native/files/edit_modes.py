from collections.abc import Callable
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol

from ovid_core.models import BaseModel, BaseRootModel
from ovid_core.tools.base import BaseTool
from pydantic import Field, model_validator

from ovid_native import _native
from ovid_native.files.models import WorkspaceFilesToolResult
from ovid_native.workspace._subscriptions import CallbackSubscription, ListenerRegistry
from ovid_native.workspace.errors import WorkspaceClosedError, WorkspaceEditModeError


if TYPE_CHECKING:
    from ovid_native.workspace.models import WorkspaceSession


class EditMode(StrEnum):
    HASHLINE = 'hashline'
    REPLACE = 'replace'
    PATCH = 'patch'
    APPLY_PATCH = 'apply_patch'


class EditModeId(BaseRootModel[str]):
    @model_validator(mode='after')
    def validate_namespace(self) -> EditModeId:
        if '.' not in self.root or self.root.startswith('.') or self.root.endswith('.'):
            raise ValueError('custom edit mode IDs must be globally namespaced')
        return self


class EditModeSelection(BaseModel):
    mode: str
    generation: int = Field(ge=1)


class WorkspaceMutation(Protocol):
    @property
    def mode(self) -> str: ...

    @property
    def mode_generation(self) -> int: ...

    @property
    def policy_generation(self) -> int: ...

    @property
    def edit_policy_generation(self) -> int: ...


class EditModeProvider(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def required_operations(self) -> frozenset[str]: ...

    def bind(
        self,
        workspace: WorkspaceSession,
        state: EditModeSelection,
    ) -> BaseTool[Any, Any, WorkspaceFilesToolResult]: ...


type EditModeListener = Callable[[EditModeSelection], None]


class Subscription(CallbackSubscription):
    pass


class EditModeState:
    def __init__(self, files: _native.NativeFilesState) -> None:
        self._files = files
        self._listeners = ListenerRegistry[EditModeSelection]()
        self._registered = {mode.value for mode in EditMode}

    @property
    def current(self) -> EditModeSelection:
        self._ensure_open()
        mode, generation = _native.get_files_edit_mode(self._files)
        return EditModeSelection(mode=mode, generation=generation)

    def set(self, mode: EditMode | EditModeId | str) -> EditModeSelection:
        self._ensure_open()
        selected = mode.root if isinstance(mode, EditModeId) else str(mode)
        if selected not in self._registered:
            raise WorkspaceEditModeError(f'Workspace edit mode is not registered: {selected}')
        previous = self.current
        try:
            selected_mode, generation = _native.set_files_edit_mode(self._files, selected)
        except _native.NativeWorkspaceEditModeError as error:
            raise WorkspaceEditModeError(str(error)) from error
        selection = EditModeSelection(mode=selected_mode, generation=generation)
        if selection != previous:
            self._listeners.publish(selection)
        return selection

    def register(self, mode: EditModeId | str) -> EditModeId:
        self._ensure_open()
        try:
            identifier = mode if isinstance(mode, EditModeId) else EditModeId(mode)
        except ValueError as error:
            raise WorkspaceEditModeError(str(error)) from error
        if identifier.root in self._registered:
            raise WorkspaceEditModeError(f'Workspace edit mode is already registered: {identifier.root}')
        try:
            _native.register_files_edit_mode(self._files, identifier.root)
        except _native.NativeWorkspaceEditModeError as error:
            raise WorkspaceEditModeError(str(error)) from error
        self._registered.add(identifier.root)
        return identifier

    def subscribe(self, listener: EditModeListener) -> Subscription:
        return self._listeners.subscribe(listener, Subscription)

    def capture(self) -> _native.NativeWorkspaceMutation:
        self._ensure_open()
        return _native.capture_files_mutation(self._files)

    def _ensure_open(self) -> None:
        if _native.is_files_state_closed(self._files):
            raise WorkspaceClosedError('Workspace session is closed')
