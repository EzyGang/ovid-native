from ovid_core.models import BaseModel
from pydantic import Field

from ovid_native import _native
from ovid_native.workspace._native_workspace import ensure_workspace_open


class WorkspacePolicy(BaseModel):
    """Read and observation limits of a workspace session. `EditPolicy` holds the edit settings."""

    max_read_bytes: int = Field(default=4 * 1024 * 1024, ge=1)
    max_observation_file_bytes: int = Field(default=64 * 1024 * 1024, ge=1)
    max_observation_entries: int = Field(default=4096, ge=1)
    max_observation_store_bytes: int = Field(default=8 * 1024 * 1024, ge=1)


class WorkspacePolicyGeneration(BaseModel):
    policy: WorkspacePolicy
    generation: int = Field(ge=1)


class WorkspacePolicyState:
    def __init__(self, workspace: _native.NativeWorkspace) -> None:
        self._workspace = workspace

    @property
    def current(self) -> WorkspacePolicyGeneration:
        ensure_workspace_open(self._workspace)
        return _convert_policy_generation(_native.get_workspace_policy(self._workspace))

    def set(self, policy: WorkspacePolicy) -> WorkspacePolicyGeneration:
        ensure_workspace_open(self._workspace)
        native = _native.set_workspace_policy(
            self._workspace,
            (
                policy.max_read_bytes,
                policy.max_observation_file_bytes,
                policy.max_observation_entries,
                policy.max_observation_store_bytes,
            ),
        )
        return _convert_policy_generation(native)

    def update(self, **changes: int) -> WorkspacePolicyGeneration:
        values = self.current.policy.model_dump()
        values.update(changes)
        return self.set(WorkspacePolicy.model_validate(values))


def _convert_policy_generation(native: _native.NativeWorkspacePolicy) -> WorkspacePolicyGeneration:
    max_read_bytes, max_observation_file_bytes, max_observation_entries, max_observation_store_bytes, generation = (
        native
    )
    return WorkspacePolicyGeneration(
        policy=WorkspacePolicy(
            max_read_bytes=max_read_bytes,
            max_observation_file_bytes=max_observation_file_bytes,
            max_observation_entries=max_observation_entries,
            max_observation_store_bytes=max_observation_store_bytes,
        ),
        generation=generation,
    )
