from collections.abc import Sequence

from ovid_native import _native
from ovid_native.files.edit_modes import EditMode, EditModeId, EditModeProvider, EditModeState
from ovid_native.files.policy import EditPolicy, EditPolicyState


class FilesState:
    def __init__(
        self,
        workspace: _native.NativeWorkspace,
        *,
        providers: Sequence[EditModeProvider],
        edit_mode: EditMode | EditModeId | str,
        edit_policy: EditPolicy | None,
    ) -> None:
        self.native = _native.create_files_state(workspace)
        self.providers = tuple(providers)
        self.edit_mode = EditModeState(self.native)
        for provider in self.providers:
            self.edit_mode.register(provider.id)
        self.edit_mode.set(edit_mode)

        self.edit_policy = EditPolicyState(self.native)
        if edit_policy is not None:
            self.edit_policy.set(edit_policy)

    def close(self) -> None:
        _native.close_files_state(self.native)
