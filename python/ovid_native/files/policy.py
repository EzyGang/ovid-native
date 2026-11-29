from ovid_core.models import BaseModel
from pydantic import Field

from ovid_native import _native
from ovid_native.workspace.errors import WorkspaceClosedError


class EditPolicy(BaseModel):
    allow_fuzzy_replace: bool = False
    fuzzy_replace_threshold: float = Field(default=0.9, ge=0, le=1)
    create_parent_directories: bool = False


class EditPolicyGeneration(BaseModel):
    policy: EditPolicy
    generation: int = Field(ge=1)


class EditPolicyState:
    def __init__(self, files: _native.NativeFilesState) -> None:
        self._files = files

    @property
    def current(self) -> EditPolicyGeneration:
        self._ensure_open()
        return _edit_policy_generation(_native.files_edit_policy(self._files))

    def set(self, policy: EditPolicy) -> EditPolicyGeneration:
        self._ensure_open()
        native = _native.files_set_edit_policy(
            self._files,
            (policy.allow_fuzzy_replace, policy.fuzzy_replace_threshold, policy.create_parent_directories),
        )
        return _edit_policy_generation(native)

    def update(self, **changes: bool | float) -> EditPolicyGeneration:
        values = self.current.policy.model_dump()
        values.update(changes)
        return self.set(EditPolicy.model_validate(values))

    def _ensure_open(self) -> None:
        if _native.files_is_closed(self._files):
            raise WorkspaceClosedError('Workspace session is closed')


def _edit_policy_generation(native: _native.NativeEditPolicy) -> EditPolicyGeneration:
    allow_fuzzy_replace, fuzzy_replace_threshold, create_parent_directories, generation = native
    return EditPolicyGeneration(
        policy=EditPolicy(
            allow_fuzzy_replace=allow_fuzzy_replace,
            fuzzy_replace_threshold=fuzzy_replace_threshold,
            create_parent_directories=create_parent_directories,
        ),
        generation=generation,
    )
