"""Several processes that keep snapshots of one workspace in one store."""

import asyncio
import ctypes
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from pytest_mock import MockerFixture
from snapshot_support import list_snapshot, run_git, write_files

from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.indexes import is_process_alive
from ovid_native.snapshots.runner import GitRunner


WRITER = """
import asyncio, sys
from pathlib import Path
from ovid_native.snapshots.git import GitSnapshotStore

async def run(state, project, name):
    store = GitSnapshotStore(Path(state))
    for number in range(5):
        Path(project, f'{name}-{number}').write_text(name)
        print(await store.snapshot(Path(project)))

asyncio.run(run(*sys.argv[1:]))
"""


def start_writer(state: Path, project: Path, name: str) -> subprocess.Popen[str]:
    command = (sys.executable, '-c', WRITER, str(state), str(project), name)
    return subprocess.Popen(command, stdout=subprocess.PIPE, text=True)


def test_two_processes_snapshot_one_folder_at_the_same_time(tmp_path: Path) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {f'file-{number}': 'one\n' for number in range(100)})

    writers = [start_writer(state, project, name) for name in ('first', 'second')]
    snapshots = [writer.communicate(timeout=120)[0].split() for writer in writers]
    last = asyncio.run(GitSnapshotStore(state).snapshot(project))

    assert [(writer.returncode, len(ids)) for writer, ids in zip(writers, snapshots, strict=True)] == [(0, 5), (0, 5)]
    # Each snapshot is in the history of the ref, so no garbage collection removes it.
    assert {*snapshots[0], *snapshots[1]} <= {*run_git(state / 'store.git', 'rev-list', last).split()}
    assert [folder.suffix for folder in (state / 'indexes').iterdir()] == [f'.{os.getpid()}']


def test_a_process_takes_over_an_index_and_ignores_the_lock_of_a_killed_process(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'a.txt': 'one\n'})
    pid = mocker.patch('ovid_native.snapshots.runner.os.getpid')
    alive = mocker.patch('ovid_native.snapshots.indexes.is_process_alive', return_value=True)

    def take(process: int) -> list[str]:
        pid.return_value = process
        snapshot_id = asyncio.run(GitSnapshotStore(state).snapshot(project))
        assert list_snapshot(state, snapshot_id) == ['a.txt']
        return sorted(folder.suffix for folder in (state / 'indexes').iterdir())

    assert take(11) == ['.11']
    [folder] = (state / 'indexes').iterdir()
    inode = folder.stat().st_ino
    assert take(12) == ['.11', '.12']

    (folder / 'index.lock').touch()
    (folder.with_suffix('.12') / 'index').unlink()
    alive.side_effect = lambda process: process == 13
    assert take(13) == ['.13']
    assert folder.with_suffix('.13').stat().st_ino == inode


def test_a_process_waits_until_another_one_created_the_repository(tmp_path: Path) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'a.txt': 'one\n'})
    lock = state / 'store.git' / 'config.lock'
    lock.parent.mkdir(parents=True)
    lock.touch()

    with pytest.raises(SnapshotError, match='could not lock config file'):
        asyncio.run(GitSnapshotStore(state).snapshot(project))

    def finish_repository() -> None:
        lock.unlink()
        run_git(state, 'init', '-q', '--bare', str(lock.parent))

    timer = threading.Timer(0.3, finish_repository)
    timer.start()
    assert list_snapshot(state, asyncio.run(GitSnapshotStore(state).snapshot(project))) == ['a.txt']
    timer.join()


def test_a_snapshot_follows_the_ref_that_another_process_moved(tmp_path: Path, mocker: MockerFixture) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'a.txt': 'one\n'})
    first = asyncio.run(GitSnapshotStore(state).snapshot(project))
    run, moved = GitRunner.run, list[str]()

    def run_after_another_process(git: GitRunner, root: Path, *arguments: str, stdin: str = '') -> str:
        if arguments[0] == 'update-ref' and not moved:
            other = run_git(state / 'store.git', 'commit-tree', f'{first}^{{tree}}', '-p', first, '-m', 'other').strip()
            moved.append(other)
            run_git(state / 'store.git', 'update-ref', arguments[1], other)
        return run(git, root, *arguments, stdin=stdin)

    mocker.patch.object(GitRunner, 'run', run_after_another_process)
    write_files(project, {'a.txt': 'two\n'})
    last = asyncio.run(GitSnapshotStore(state).snapshot(project))

    assert run_git(state / 'store.git', 'rev-list', last).split() == [last, *moved, first]


@pytest.mark.skipif(os.name == 'nt', reason='Windows folders have no permission bits')
def test_a_ref_that_git_cannot_write_makes_the_snapshot_fail(tmp_path: Path) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'a.txt': 'one\n'})
    store = GitSnapshotStore(state)

    async def run() -> None:
        await store.snapshot(project)
        write_files(project, {'a.txt': 'two\n'})
        refs = state / 'store.git' / 'refs' / 'snapshots'
        refs.chmod(0o500)
        try:
            with pytest.raises(SnapshotError, match='Git failed'):
                await store.snapshot(project)
        finally:
            refs.chmod(0o700)

    asyncio.run(run())


@pytest.mark.parametrize(('error', 'expected'), [(None, True), (ProcessLookupError, False), (PermissionError, True)])
def test_posix_process_check_sends_signal_zero(
    mocker: MockerFixture, error: type[OSError] | None, expected: bool
) -> None:
    mocker.patch.object(sys, 'platform', 'darwin')
    kill = mocker.patch('ovid_native.snapshots.indexes.os.kill', side_effect=error)

    assert is_process_alive(42) is expected
    kill.assert_called_once_with(42, 0)


@pytest.mark.parametrize(
    ('handle', 'last_error', 'queried', 'exit_code', 'expected'),
    [(0, 5, 1, 0, True), (0, 87, 1, 0, False), (7, 0, 0, 0, True), (7, 0, 1, 259, True), (7, 0, 1, 0, False)],
)
def test_windows_process_check_asks_the_kernel_and_never_signals(
    mocker: MockerFixture, handle: int, last_error: int, queried: int, exit_code: int, expected: bool
) -> None:
    def query(_handle: int, reference: ctypes.c_ulong) -> int:
        reference._obj.value = exit_code
        return queried

    kernel32 = mocker.Mock()
    kernel32.OpenProcess.return_value = handle
    kernel32.GetExitCodeProcess.side_effect = query
    mocker.patch.object(sys, 'platform', 'win32')
    mocker.patch('ctypes.WinDLL', create=True, return_value=kernel32)
    mocker.patch('ctypes.get_last_error', create=True, return_value=last_error)
    kill = mocker.patch('ovid_native.snapshots.indexes.os.kill')

    assert is_process_alive(42) is expected
    assert kernel32.CloseHandle.call_count == (1 if handle else 0)
    kill.assert_not_called()
