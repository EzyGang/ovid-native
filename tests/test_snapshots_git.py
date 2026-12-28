import asyncio
import subprocess
import threading
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.git import DEFAULT_IGNORE_PATTERNS, GitSnapshotStore


def write_files(folder: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content)


def read_files(folder: Path) -> dict[str, str]:
    return {path.relative_to(folder).as_posix(): path.read_text() for path in folder.rglob('*') if path.is_file()}


def test_store_restores_changed_and_created_files(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    store = GitSnapshotStore(tmp_path / 'store')

    async def run() -> None:
        write_files(project, {'a.txt': 'one\n'})
        before = await store.snapshot(project)
        write_files(project, {'a.txt': 'two\n', 'b.txt': 'new\n'})
        after = await store.snapshot(project)
        write_files(project, {'c.txt': 'later\n'})

        assert await store.diff(project, before, after) == ('a.txt', 'b.txt')
        assert await store.diff(project, after) == ('c.txt',)

        await store.restore(project, before, ())
        assert read_files(project) == {'a.txt': 'two\n', 'b.txt': 'new\n', 'c.txt': 'later\n'}

        await store.restore(project, before, ('b.txt',))
        await store.restore(project, before, ('a.txt',))
        assert read_files(project) == {'a.txt': 'one\n', 'c.txt': 'later\n'}

    asyncio.run(run())


@pytest.mark.parametrize(('old', 'new'), [({'x': 'file'}, {'x/a': 'nested'}), ({'x/a': 'nested'}, {'x': 'file'})])
def test_restore_swaps_a_file_and_a_folder_of_the_same_name(
    tmp_path: Path, old: dict[str, str], new: dict[str, str]
) -> None:
    project = tmp_path / 'project'
    store = GitSnapshotStore(tmp_path / 'store')

    async def run() -> None:
        write_files(project, old)
        before = await store.snapshot(project)
        (project / 'x').rename(tmp_path / 'moved')
        write_files(project, new)
        await store.restore(project, before, await store.diff(project, before))

    asyncio.run(run())

    assert read_files(project) == old


def test_restore_keeps_a_file_outside_the_workspace_behind_a_symbolic_link(tmp_path: Path) -> None:
    project, outside = tmp_path / 'project', tmp_path / 'outside'
    write_files(project, {'a.txt': 'one\n'})
    write_files(outside, {'file': 'mine\n'})
    store = GitSnapshotStore(tmp_path / 'store')

    async def run() -> None:
        before = await store.snapshot(project)
        (project / 'folder').symlink_to(outside, target_is_directory=True)
        await store.restore(project, before, ('folder/file',))

    asyncio.run(run())

    assert read_files(outside) == {'file': 'mine\n'}


def test_store_applies_the_choices_of_the_application(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    folder = project / 'state' / 'store'
    write_files(project, {'a.txt': 'a', 'state/session': 's', 'node_modules/x': 'x', 'logs[1]/log': 'l', 'b.tmp': 'b'})

    def create_store(*patterns: str) -> GitSnapshotStore:
        return GitSnapshotStore(
            folder,
            excluded_folders=(project / 'state', project / 'logs[1]', tmp_path / 'elsewhere'),
            ignore_patterns=(*DEFAULT_IGNORE_PATTERNS, *patterns),
            author_name='Acme',
            author_email='undo@acme.invalid',
            message='acme undo',
            ref_prefix='refs/acme',
        )

    def show(*arguments: str) -> str:
        return subprocess.run(
            ('git', '--git-dir', str(folder / 'store.git'), *arguments), check=True, capture_output=True, text=True
        ).stdout

    first = asyncio.run(create_store('*.tmp').snapshot(project))
    second = asyncio.run(create_store().snapshot(project))

    assert show('ls-tree', '-r', '--name-only', first) == 'a.txt\n'
    assert show('ls-tree', '-r', '--name-only', second) == 'a.txt\nb.tmp\n'
    assert show('log', '-1', '--format=%an %ae %cn %ce %s', first) == (
        'Acme undo@acme.invalid Acme undo@acme.invalid acme undo\n'
    )
    [ref] = show('for-each-ref', '--format=%(objectname) %(refname)').splitlines()
    assert ref.startswith(f'{second} refs/acme/')


def test_store_raises_a_snapshot_error_for_an_unknown_id_and_a_missing_workspace(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    write_files(project, {'a.txt': 'one\n'})
    store = GitSnapshotStore(tmp_path / 'store')

    async def run() -> None:
        snapshot_id = await store.snapshot(project)
        with pytest.raises(SnapshotError, match='Git failed'):
            await store.diff(project, '0' * 40)
        with pytest.raises(SnapshotError, match='Git failed'):
            await store.diff(project, f'--output={tmp_path / "written"}', snapshot_id)
        with pytest.raises(SnapshotError, match='not accessible'):
            await store.snapshot(tmp_path / 'missing')

    asyncio.run(run())

    assert not (tmp_path / 'written').exists()


def test_cancelled_snapshot_waits_for_git_and_does_not_block_the_next_one(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    project = tmp_path / 'project'
    write_files(project, {'a.txt': 'one\n'})
    store = GitSnapshotStore(tmp_path / 'store')
    started, release = threading.Event(), threading.Event()
    run_process = subprocess.run

    def run_after_release(
        command: tuple[str, ...], *, cwd: Path, env: dict[str, str], stdin: int, capture_output: bool, check: bool
    ) -> subprocess.CompletedProcess[bytes]:
        started.set()
        release.wait(timeout=10)
        return run_process(command, cwd=cwd, env=env, stdin=stdin, capture_output=capture_output, check=check)

    mocker.patch('ovid_native.snapshots.git.subprocess.run', side_effect=run_after_release)

    async def run() -> None:
        task = asyncio.create_task(store.snapshot(project))
        await asyncio.to_thread(started.wait, 10)
        task.cancel()
        await asyncio.wait((task,), timeout=0.05)
        assert not task.done()

        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await store.diff(project, await store.snapshot(project)) == ()

    asyncio.run(run())
