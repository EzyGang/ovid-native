"""An undo checks each target first, keeps the way back, and changes no file that the store cannot hold."""

import asyncio
import os
from collections.abc import Sequence
from pathlib import Path

import pytest
from snapshot_support import build_run, read_files, write_files

from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.undo import apply_undo, plan_undo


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
