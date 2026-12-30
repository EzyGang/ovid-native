"""Workspaces with many files, with files that Git cannot read, and with a relative path."""

import asyncio
import contextlib
import os
import subprocess
from pathlib import Path

import pytest
from ovid_core.errors import ToolExecutionError
from ovid_core.hooks import ToolCall
from ovid_core.runtime import ConversationId, RunContext, RunId
from ovid_core.tools import ToolEffect, ToolExecutionContext
from pytest_mock import MockerFixture
from snapshot_support import build_run, list_snapshot, prevent_reads, read_files, run_git, write_files

from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.hook import SnapshotHook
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


def test_snapshot_skips_a_name_and_a_repository_that_git_refuses(tmp_path: Path) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    # Git refuses the name `git~1` on each system, the same as it refuses `NUL` on Windows.
    write_files(project, {'a.txt': 'one\n', 'git~1': 'one\n', 'empty-clone/x': 'one\n', 'gone': 'one\n'})
    run_git(project / 'empty-clone', 'init', '-q')
    store = GitSnapshotStore(state)

    async def run() -> tuple[str, ...]:
        await store.snapshot(project)
        (project / 'gone').unlink()
        before = await store.snapshot(project)
        assert list_snapshot(state, before) == ['a.txt']
        write_files(project, {'a.txt': 'two\n', 'git~1': 'two\n'})
        plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
        return (await apply_undo(store, root=project, plan=plan)).paths

    assert asyncio.run(run()) == ('a.txt',)
    assert ((project / 'a.txt').read_text(), (project / 'git~1').read_text()) == ('one\n', 'two\n')


@needs_permission_bits
def test_snapshot_skips_what_git_cannot_add_and_an_undo_does_not_touch_it(tmp_path: Path) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'a.txt': 'one\n', 'was-open': 'one\n', 'closed': 'one\n', 'dir/x': 'one\n'})
    write_files(project, {'empty-clone/x': 'one\n', 'gone': 'one\n'})
    run_git(project / 'empty-clone', 'init', '-q')
    os.mkfifo(project / 'pipe')
    store = GitSnapshotStore(state)

    async def run() -> None:
        await store.snapshot(project)
        (project / 'pipe').unlink()
        (project / 'gone').unlink()
        write_files(project, {'unlisted/x': 'one\n'})
        os.mkfifo(project / 'a.pipe')
        for name, mode in (('was-open', 0), ('closed', 0), ('dir', 0), ('unlisted', 0o600)):
            (project / name).chmod(mode)
        before = await store.snapshot(project)
        assert 'gone' not in list_snapshot(state, before)
        for name in ('was-open', 'closed', 'dir', 'unlisted'):
            (project / name).chmod(0o700)
        write_files(project, {'a.txt': 'two\n', 'was-open': 'two\n', 'closed': 'two\n', 'dir/y': 'two\n'})
        run_git(project / 'empty-clone', 'add', '-A')
        run_git(project / 'empty-clone', 'commit', '-qm', 'first')
        plan = await plan_undo(store, root=project, snapshots=build_run(before, await store.snapshot(project)))
        assert (plan.paths, plan.conflicts) == (('a.txt',), ())
        assert (await apply_undo(store, root=project, plan=plan)).skipped == ()

    asyncio.run(run())

    (project / 'a.pipe').unlink()
    assert (project / 'empty-clone' / 'x').exists()
    files = {name: content for name, content in read_files(project).items() if not name.startswith('empty-clone')}
    assert files == {
        'a.txt': 'one\n',
        'was-open': 'two\n',
        'closed': 'two\n',
        'dir/x': 'one\n',
        'dir/y': 'two\n',
        'unlisted/x': 'one\n',
    }


def test_undo_leaves_a_changed_file_that_nobody_can_read_now(tmp_path: Path) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'a.txt': 'one\n', 'b.txt': 'one\n'})
    store = GitSnapshotStore(state)

    async def run() -> None:
        before = await store.snapshot(project)
        write_files(project, {'a.txt': 'two\n', 'b.txt': 'two\n'})
        after = await store.snapshot(project)
        # With another time, Git reads the file again.
        os.utime(project / 'b.txt', (1, 1))
        with prevent_reads(project / 'b.txt'):
            assert list_snapshot(state, await store.snapshot(project)) == ['a.txt', 'b.txt']
            plan = await plan_undo(store, root=project, snapshots=build_run(before, after))
            assert (plan.paths, plan.conflicts) == (('a.txt', 'b.txt'), ())
            assert (await apply_undo(store, root=project, plan=plan)).skipped == ('b.txt',)

    asyncio.run(run())

    assert read_files(project) == {'a.txt': 'one\n', 'b.txt': 'two\n'}


def test_a_store_that_git_cannot_write_denies_the_tool_call_with_the_reason(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    project = tmp_path / 'project'
    write_files(project, {'a.txt': 'one\n'})
    store = GitSnapshotStore(tmp_path / 'store')
    hook = SnapshotHook[None](store=store, root=project, record=mocker.AsyncMock())
    context = ToolExecutionContext(
        run=RunContext(deps=None, run_id=RunId.new(), conversation_id=ConversationId.new()), tool_call_id='call'
    )
    call = ToolCall(tool_name='write', tool_call_id='call', arguments={}, source='ovid', effect=ToolEffect())

    async def run() -> None:
        await store.snapshot(project)
        write_files(project, {'b.txt': 'new\n'})
        (project / 'a.txt').unlink()
        (index,) = (tmp_path / 'store' / 'indexes').glob('*/index')
        index.with_name('index.lock').touch()
        with pytest.raises(ToolExecutionError, match='snapshot of the workspace failed. .*index.lock'):
            await hook.handle_tool_start(context, call)

    asyncio.run(run())


@needs_permission_bits
def test_a_workspace_without_read_permission_gets_no_empty_snapshot(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    write_files(project, {'a.txt': 'one\n'})
    project.chmod(0o300)

    try:
        with pytest.raises(SnapshotError, match='not accessible'):
            asyncio.run(GitSnapshotStore(tmp_path / 'store').snapshot(project))
    finally:
        project.chmod(0o700)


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
