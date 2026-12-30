"""Workspaces with many files, with files that Git cannot read, and with a relative path."""

import asyncio
import contextlib
import os
import subprocess
from pathlib import Path

import pytest
from pytest_mock import MockerFixture
from snapshot_support import build_run, read_files, write_files

from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.undo import apply_undo, plan_undo


needs_permission_bits = pytest.mark.skipif(os.name == 'nt', reason='Windows has no permission bits or named pipes')


def test_no_command_line_grows_with_the_number_of_files(tmp_path: Path, mocker: MockerFixture) -> None:
    project = tmp_path / 'project'
    names = [f'file-{number:04}.txt' for number in range(1000)]
    write_files(project, dict.fromkeys(names, 'one\n'))
    excluded = [project / f'state-{number:04}' for number in range(1000)]
    store = GitSnapshotStore(tmp_path / 'store', excluded_folders=excluded)
    run_process = mocker.spy(subprocess, 'run')

    async def run() -> None:
        before = await store.snapshot(project)
        write_files(project, {**dict.fromkeys(names, 'two\n'), **{f'new-{name}': 'new\n' for name in names}})
        plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
        assert len((await apply_undo(store, root=project, plan=plan)).paths) == 2000

    asyncio.run(run())

    assert read_files(project) == dict.fromkeys(names, 'one\n')
    lengths = [sum(len(argument) + 1 for argument in call.args[0]) for call in run_process.call_args_list]
    assert max(lengths) < 2000


def test_store_accepts_relative_paths(tmp_path: Path) -> None:
    write_files(tmp_path / 'my-app', {'a.txt': 'one\n'})

    async def run() -> None:
        store, project = GitSnapshotStore(Path('store'), excluded_folders=(Path('my-app/state'),)), Path('my-app')
        before = await store.snapshot(project)
        write_files(project, {'a.txt': 'two\n', 'state/session': 'new\n'})
        assert await store.diff(project, before) == ('a.txt',)
        await store.restore(project, before, ('a.txt',))

    with contextlib.chdir(tmp_path):
        asyncio.run(run())

    assert (tmp_path / 'my-app' / 'a.txt').read_text() == 'one\n'
