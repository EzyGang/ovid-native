"""An undo checks each target first, keeps the way back, and changes no file that the store cannot hold."""

import asyncio
import os
from collections.abc import Sequence
from pathlib import Path

import pytest
from snapshot_support import build_run, read_files, run_git, write_files

from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.undo import UndoPlan, apply_undo, plan_redo, plan_undo


needs_permission_bits = pytest.mark.skipif(os.name == 'nt', reason='Windows folders have no permission bits')


def test_a_restore_that_fails_halfway_puts_the_files_back(tmp_path: Path) -> None:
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

    async def run() -> None:
        before = await store.snapshot(project)
        write_files(project, {'a.txt': 'two\n', 'b.txt': 'new\n'})
        plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
        with pytest.raises(SnapshotError, match='The file is in use'):
            await apply_undo(store, root=project, plan=plan)
        assert read_files(project) == {'a.txt': 'two\n', 'b.txt': 'new\n'}
        assert (await apply_undo(store, root=project, plan=plan)).paths == ('a.txt', 'b.txt')

    asyncio.run(run())

    assert read_files(project) == {'a.txt': 'one\n'}


def test_redo_brings_back_the_files_before_the_undo_also_after_a_garbage_collection_and_a_restart(
    tmp_path: Path,
) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'app.txt': 'one\n', 'notes.txt': 'one\n'})
    store = GitSnapshotStore(state)

    async def undo() -> UndoPlan:
        before = await store.snapshot(project)
        # The agent changes `app.txt` and the user changes `notes.txt` in the same run.
        write_files(project, {'app.txt': 'agent\n', 'new.txt': 'agent\n', 'notes.txt': 'user\n'})
        plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
        return await apply_undo(store, root=project, plan=plan)

    undone = asyncio.run(undo())
    assert read_files(project) == {'app.txt': 'one\n', 'notes.txt': 'one\n'}

    write_files(project, {'other.txt': 'later\n'})
    asyncio.run(store.snapshot(project))
    run_git(state / 'store.git', 'reflog', 'expire', '--expire=now', '--all')
    run_git(state / 'store.git', 'gc', '-q', '--prune=now')

    async def redo() -> tuple[UndoPlan, UndoPlan]:
        restarted = GitSnapshotStore(state)
        write_files(project, {'notes.txt': 'changed again\n'})
        refused = await plan_redo(restarted, root=project, undone=undone)
        write_files(project, {'notes.txt': 'one\n'})
        plan = await plan_redo(restarted, root=project, undone=undone)
        assert await plan_redo(restarted, root=project, undone=UndoPlan()) == UndoPlan()
        return refused, await apply_undo(restarted, root=project, plan=plan)

    refused, redone = asyncio.run(redo())

    assert refused.conflicts == ('notes.txt',)
    assert (redone.paths, redone.conflicts) == (('app.txt', 'new.txt', 'notes.txt'), ())
    assert read_files(project) == {
        'app.txt': 'agent\n',
        'new.txt': 'agent\n',
        'notes.txt': 'user\n',
        'other.txt': 'later\n',
    }
