"""An undo checks each target first, keeps the way back, and changes no file that the store cannot hold."""

import os
from collections.abc import Sequence
from pathlib import Path

import pytest
from pytest_mock import MockerFixture
from snapshot_support import build_run, create_clone, read_files, run_git, write_files

from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.undo import UndoPlan, apply_undo, plan_redo, plan_undo


async def test_undo_restores_the_files_and_names_the_repository_that_the_turn_cloned(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    write_files(project, {'b.txt': 'one\n', 'x': 'file\n'})
    store = GitSnapshotStore(tmp_path / 'store')

    before = await store.snapshot(project)
    write_files(project, {'a.txt': 'new\n', 'b.txt': 'two\n'})
    (project / 'x').unlink()
    create_clone(project / 'vendor')
    create_clone(project / 'x' / 'clone')
    plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
    undone = await apply_undo(store, root=project, plan=plan)

    assert (undone.paths, undone.skipped) == (('a.txt', 'b.txt'), ('vendor', 'x', 'x/clone'))
    assert (project / 'b.txt').read_text() == 'one\n'
    assert not (project / 'a.txt').exists()
    assert all((project / name / 'library.txt').exists() for name in ('vendor', 'x/clone'))


async def test_undo_keeps_the_files_of_a_repository_that_lost_its_git_folder(tmp_path: Path) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    create_clone(project / 'vendor')

    before = await GitSnapshotStore(state).snapshot(project)
    (project / 'vendor' / '.git').rename(tmp_path / 'moved')
    # An index that knows the repository keeps it as a repository.
    (state / 'indexes').rename(tmp_path / 'indexes')
    store = GitSnapshotStore(state)
    plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
    undone = await apply_undo(store, root=project, plan=plan)

    assert undone.skipped == ('vendor', 'vendor/library.txt')
    assert read_files(project) == {'vendor/library.txt': 'one\n'}


async def test_restore_skips_a_path_that_another_file_blocks(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    write_files(project, {'.gitignore': '*.key\n', 'a': 'one\n', 'b/x': 'one\n'})
    store = GitSnapshotStore(tmp_path / 'store')

    before = await store.snapshot(project)
    for name in ('a', 'b'):
        (project / name).rename(tmp_path / name)
    write_files(project, {'a/new': 'new\n', 'a/private.key': 'mine\n', 'b': 'mine\n'})
    assert (await store.restore(project, before, ('a', 'a/new', 'b/x'))) == ('a', 'b/x')
    assert read_files(project) == {'.gitignore': '*.key\n', 'a/private.key': 'mine\n', 'b': 'mine\n'}


@pytest.mark.skipif(os.name == 'nt', reason='Windows needs a privilege to create a symlink')
async def test_restore_replaces_a_link_and_writes_nothing_behind_one(tmp_path: Path) -> None:
    project, outside = tmp_path / 'project', tmp_path / 'outside'
    write_files(project, {'c/x': 'one\n', 'd': 'one\n'})
    write_files(outside, {'x': 'mine\n'})
    store = GitSnapshotStore(tmp_path / 'store')

    before = await store.snapshot(project)
    for name in ('c', 'd'):
        (project / name).rename(tmp_path / name)
    (project / 'c').symlink_to(outside, target_is_directory=True)
    (project / 'd').symlink_to(outside / 'x')
    assert (await store.restore(project, before, ('c/x', 'd'))) == ('c/x',)
    assert read_files(outside) == {'x': 'mine\n'}
    assert not (project / 'd').is_symlink()
    assert (project / 'd').read_text() == 'one\n'


async def test_restore_keeps_a_file_that_the_store_cannot_hold_now(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    write_files(project, {'config.txt': 'one\n'})
    store = GitSnapshotStore(tmp_path / 'store')

    before = await store.snapshot(project)
    (project / 'config.txt').unlink()
    await store.snapshot(project)
    write_files(project, {'.gitignore': 'config.txt\n', 'config.txt': 'mine\n'})
    assert (await store.restore(project, before, ('config.txt',))) == ('config.txt',)
    assert (project / 'config.txt').read_text() == 'mine\n'


async def test_restore_changes_no_file_when_a_folder_is_not_writable(tmp_path: Path, mocker: MockerFixture) -> None:
    project = tmp_path / 'project'
    write_files(project, {'a.txt': 'one\n', 'locked/b.txt': 'one\n'})
    store = GitSnapshotStore(tmp_path / 'store')

    before = await store.snapshot(project)
    write_files(project, {'a.txt': 'two\n', 'locked/b.txt': 'two\n', 'new.txt': 'new\n'})
    plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
    mocker.patch.object(os, 'access', side_effect=lambda path, mode: Path(path).name != 'locked')
    with pytest.raises(SnapshotError, match='this folder is not writable: .*locked'):
        await apply_undo(store, root=project, plan=plan)

    assert read_files(project) == {'a.txt': 'two\n', 'locked/b.txt': 'two\n', 'new.txt': 'new\n'}


async def test_a_restore_that_fails_halfway_puts_the_files_back(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    write_files(project, {'a.txt': 'one\n'})

    class FailingStore(GitSnapshotStore):
        failures = 1

        async def restore(self, root: Path, snapshot_id: str, paths: Sequence[str]) -> tuple[str, ...]:
            skipped = await super().restore(root, snapshot_id, paths)
            if self.failures:
                self.failures -= 1
                raise SnapshotError('The file is in use')
            return skipped

    store = FailingStore(tmp_path / 'store')

    before = await store.snapshot(project)
    write_files(project, {'a.txt': 'two\n', 'b.txt': 'new\n'})
    plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
    with pytest.raises(SnapshotError, match='The file is in use'):
        await apply_undo(store, root=project, plan=plan)
    assert read_files(project) == {'a.txt': 'two\n', 'b.txt': 'new\n'}
    assert (await apply_undo(store, root=project, plan=plan)).paths == ('a.txt', 'b.txt')

    assert read_files(project) == {'a.txt': 'one\n'}


async def test_redo_brings_back_the_files_before_the_undo_also_after_a_garbage_collection_and_a_restart(
    tmp_path: Path,
) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'app.txt': 'one\n', 'notes.txt': 'one\n'})
    store = GitSnapshotStore(state)

    before = await store.snapshot(project)
    # The agent changes `app.txt` and the user changes `notes.txt` in the same run.
    write_files(project, {'app.txt': 'agent\n', 'new.txt': 'agent\n', 'notes.txt': 'user\n'})
    plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
    undone = await apply_undo(store, root=project, plan=plan)
    assert read_files(project) == {'app.txt': 'one\n', 'notes.txt': 'one\n'}

    write_files(project, {'other.txt': 'later\n'})
    await store.snapshot(project)
    run_git(state / 'store.git', 'reflog', 'expire', '--expire=now', '--all')
    run_git(state / 'store.git', 'gc', '-q', '--prune=now')

    restarted = GitSnapshotStore(state)
    write_files(project, {'notes.txt': 'changed again\n'})
    refused = await plan_redo(restarted, root=project, undone=undone)
    write_files(project, {'notes.txt': 'one\n'})
    plan = await plan_redo(restarted, root=project, undone=undone)
    assert await plan_redo(restarted, root=project, undone=UndoPlan()) == UndoPlan()
    redone = await apply_undo(restarted, root=project, plan=plan)

    assert refused.conflicts == ('notes.txt',)
    assert (redone.paths, redone.conflicts) == (('app.txt', 'new.txt', 'notes.txt'), ())
    assert read_files(project) == {
        'app.txt': 'agent\n',
        'new.txt': 'agent\n',
        'notes.txt': 'user\n',
        'other.txt': 'later\n',
    }
