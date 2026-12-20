import asyncio
from importlib.metadata import metadata
from pathlib import Path

import pytest
from pydantic import ValidationError
from pytest_mock import MockerFixture

from ovid_native import _native
from ovid_native.files import (
    ApplyPatchEditRequest,
    EditMode,
    EditPolicy,
    EditPolicyGeneration,
    ReadLineRange,
    WorkspaceDirectoryTreeLine,
    WorkspaceDirectoryTreeReadRequest,
    WorkspaceEditModeError,
    WorkspaceFileReadRequest,
    WorkspaceFilesToolResult,
    WorkspacePartialCommitError,
    WorkspaceReadError,
    WorkspaceReadRequest,
    WorkspaceStaleError,
    WorkspaceWriteRequest,
)
from ovid_native.files.models import PatchEditEntry, WorkspaceReadDirectoryResult
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.errors import WorkspaceClosedError, WorkspaceOperationUnavailableError, WorkspacePathError
from ovid_native.workspace.observations import WorkspaceChangeEvent, WorkspaceLineRange, WorkspaceObservationRequest
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession


def test_request_models_reject_invalid_ranges_and_mutation_combinations() -> None:
    with pytest.raises(ValidationError, match='cannot precede'):
        ReadLineRange(start=2, end=1)
    with pytest.raises(ValidationError, match='cannot overlap'):
        WorkspaceFileReadRequest(
            path='source.txt',
            ranges=(ReadLineRange(start=1, end=2), ReadLineRange(start=2, end=3)),
        )
    with pytest.raises(ValidationError):
        WorkspaceDirectoryTreeReadRequest(path='.', child_limit=0)
    with pytest.raises(ValidationError, match='omitted directory tree lines'):
        WorkspaceDirectoryTreeLine(depth=0, name='invalid', kind='omitted')
    with pytest.raises(ValidationError, match='directory tree entry lines'):
        WorkspaceDirectoryTreeLine(depth=0, name='', kind='file', omitted_entries=1)
    with pytest.raises(ValidationError):
        WorkspaceFilesToolResult(content='invalid', metadata={'kind': 'file'})
    with pytest.raises(ValidationError, match='requires expected_observation'):
        WorkspaceWriteRequest(path='source.txt', content='content', operation='replace')
    with pytest.raises(ValidationError, match='does not accept expected_observation'):
        WorkspaceWriteRequest(path='source.txt', content='content', expected_observation='ABCD')
    with pytest.raises(ValidationError, match='does not accept create_parents'):
        WorkspaceWriteRequest(
            path='source.txt',
            content='content',
            operation='replace',
            expected_observation='ABCD',
            create_parents=True,
        )
    with pytest.raises(ValidationError, match='requires diff'):
        PatchEditEntry(operation='update')
    with pytest.raises(ValidationError, match='does not accept'):
        PatchEditEntry(operation='delete', diff='@@\n-old\n+new')
    with pytest.raises(ValidationError, match='does not accept destination'):
        PatchEditEntry(operation='create', diff='+content', destination='moved.txt')

    rendered = WorkspaceReadDirectoryResult(path='.', entries=(), truncated=True).render()
    assert rendered == '[.]\n[directory listing truncated]'


def test_distribution_exposes_files_profile() -> None:
    profiles = metadata('ovid-native').get_all('Provides-Extra')
    assert profiles is not None
    assert {'files', 'all'} <= set(profiles)


def test_edit_mode_state_notifies_once_and_translates_failures(tmp_path: Path, mocker: MockerFixture) -> None:
    workspace = NativeWorkspaceSession(root=tmp_path)
    selections = []
    subscription = workspace.edit_mode.subscribe(selections.append)

    assert workspace.edit_mode.set(EditMode.APPLY_PATCH).generation == 1
    selected = workspace.edit_mode.set(EditMode.PATCH)
    assert selected.mode == 'patch'
    assert selected.generation == 2
    assert selections == [selected]
    assert workspace.edit_mode.capture().mode == 'patch'
    subscription.close()
    subscription.close()
    workspace.edit_mode.set(EditMode.REPLACE)
    assert selections == [selected]

    with pytest.raises(WorkspaceEditModeError, match='not registered'):
        workspace.edit_mode.set('unsupported')

    assert workspace.edit_mode.register('example.semantic_patch').root == 'example.semantic_patch'
    with pytest.raises(WorkspaceEditModeError, match='globally namespaced'):
        workspace.edit_mode.register('invalid')
    with pytest.raises(WorkspaceEditModeError, match='already registered'):
        workspace.edit_mode.register('example.semantic_patch')

    register_error = _native.NativeWorkspaceEditModeError('native registration failure')
    mocker.patch.object(_native, 'register_files_edit_mode', side_effect=register_error)
    with pytest.raises(WorkspaceEditModeError, match='native registration failure'):
        workspace.edit_mode.register('example.native_failure')

    native_error = _native.NativeWorkspaceEditModeError('native mode failure')
    mocker.patch.object(_native, 'set_files_edit_mode', side_effect=native_error)
    with pytest.raises(WorkspaceEditModeError, match='native mode failure'):
        workspace.edit_mode.set(EditMode.PATCH)
    asyncio.run(workspace.close())


def test_edit_policy_state_versions_changes_and_mutations_capture_both_generations(tmp_path: Path) -> None:
    workspace = WorkspaceSessionBuilder.create_native(
        root=tmp_path, edit_policy=EditPolicy(allow_fuzzy_replace=True)
    ).build()
    initial = workspace.edit_policy.current
    captured = workspace.edit_mode.capture()
    updated = workspace.edit_policy.update(create_parent_directories=False)
    unchanged = workspace.edit_policy.set(updated.policy)
    workspace.policy.update(max_read_bytes=1024)
    current = workspace.edit_mode.capture()

    assert initial == EditPolicyGeneration(policy=EditPolicy(allow_fuzzy_replace=True), generation=2)
    assert updated.policy == EditPolicy(allow_fuzzy_replace=True, create_parent_directories=False)
    assert (updated.generation, unchanged.generation) == (3, 3)
    assert (captured.policy_generation, captured.edit_policy_generation) == (1, 2)
    assert (current.policy_generation, current.edit_policy_generation) == (2, 3)
    asyncio.run(workspace.close())


def test_session_allocates_files_state_only_when_files_are_enabled(tmp_path: Path, mocker: MockerFixture) -> None:
    files_create = mocker.spy(_native, 'create_files_state')
    without_files = NativeWorkspaceSession(root=tmp_path, enabled_operations=frozenset({WorkspaceOperation.SEARCH}))
    files_create.assert_not_called()
    with pytest.raises(WorkspaceOperationUnavailableError, match='files'):
        _ = without_files.edit_policy
    with_files = NativeWorkspaceSession(root=tmp_path)
    files_create.assert_called_once()

    asyncio.run(without_files.close())
    asyncio.run(with_files.close())


def test_observation_service_revision_resolution_and_closed_state(tmp_path: Path) -> None:
    (tmp_path / 'source.txt').write_text('one\ntwo\n')
    workspace = NativeWorkspaceSession(root=tmp_path)
    assert workspace.observations.session_id == workspace.id
    observed = asyncio.run(
        workspace.observations.observe_file(
            WorkspaceObservationRequest(
                path='source.txt',
                expected_revision='1',
                visible_ranges=(WorkspaceLineRange(start=1, end=1),),
            )
        )
    )
    assert observed.observation is not None
    resolved = asyncio.run(workspace.observations.resolve_observation('source.txt', observed.observation.tag))
    assert resolved == observed.observation
    without_revision = asyncio.run(
        workspace.observations.observe_file(
            WorkspaceObservationRequest(
                path='source.txt',
                visible_ranges=(WorkspaceLineRange(start=2, end=2),),
            )
        )
    )
    assert without_revision.observation is not None
    edit_mode = workspace.edit_mode
    policy = workspace.policy
    edit_policy = workspace.edit_policy
    files = workspace.files
    asyncio.run(workspace.close())
    with pytest.raises(WorkspaceClosedError):
        _ = edit_mode.current
    with pytest.raises(WorkspaceClosedError):
        edit_mode.capture()
    with pytest.raises(WorkspaceClosedError):
        _ = policy.current
    with pytest.raises(WorkspaceClosedError):
        _ = edit_policy.current
    with pytest.raises(WorkspaceClosedError):
        asyncio.run(files.read(WorkspaceReadRequest(path='source.txt')))


def test_observation_expected_revision_and_generic_read_dispatch(tmp_path: Path) -> None:
    (tmp_path / 'source.txt').write_text('source\n')
    workspace = NativeWorkspaceSession(root=tmp_path)

    directory = asyncio.run(workspace.files.read(WorkspaceReadRequest(path='.')))
    assert directory.kind == 'directory'
    with pytest.raises(WorkspaceReadError, match='do not accept line ranges'):
        asyncio.run(workspace.files.read(WorkspaceReadRequest(path='.', ranges=(ReadLineRange(start=1),))))
    with pytest.raises(WorkspacePathError, match='cannot inspect'):
        asyncio.run(workspace.files.read(WorkspaceReadRequest(path='missing.txt')))
    with pytest.raises(WorkspaceStaleError, match='Workspace revision changed'):
        asyncio.run(
            workspace.observations.observe_file(
                WorkspaceObservationRequest(
                    path='source.txt',
                    expected_revision='999',
                    visible_ranges=(WorkspaceLineRange(start=1, end=1),),
                )
            )
        )
    asyncio.run(workspace.close())


def test_partial_commit_publishes_landed_changes(tmp_path: Path, mocker: MockerFixture) -> None:
    workspace = NativeWorkspaceSession(root=tmp_path)
    events: list[WorkspaceChangeEvent] = []
    subscription = workspace.change_events.subscribe(events.append)
    native_change = ('landed.txt', 'create', None, None, None, None, 2, 2)
    native_error = _native.NativeWorkspacePartialCommitError(
        'partial',
        ['landed.txt'],
        ['pending.txt'],
        [native_change],
    )
    mocker.patch.object(_native, 'apply_workspace_patch', side_effect=native_error)

    with pytest.raises(WorkspacePartialCommitError) as raised:
        asyncio.run(workspace.files.apply_patch(ApplyPatchEditRequest(input='invalid')))

    assert raised.value.landed == ('landed.txt',)
    assert raised.value.pending == ('pending.txt',)
    assert [(event.path, event.operation, event.generation, event.revision) for event in events] == [
        ('landed.txt', 'create', 2, 2)
    ]
    subscription.close()
    asyncio.run(workspace.close())
