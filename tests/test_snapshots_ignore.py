"""The ignore rules of a snapshot: the rules around the workspace, and the rules at the time of the snapshot."""

import asyncio
from pathlib import Path

import pytest
from pytest_mock import MockerFixture
from snapshot_support import build_run, list_snapshot, read_files, run_git, write_files

from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.undo import apply_undo, plan_undo


NAMES = (
    'data.db',
    'keep.tmp',
    'other.tmp',
    'logs/a.log',
    'cache/deep/x.bin',
    'cache/x.bin',
    'src/data.db',
    'src/logs/b.log',
    'src/build/out',
    'build',
    '#note',
    'a b',
)


@pytest.mark.parametrize(
    'files',
    [
        {'.gitignore': '# databases\n\n/packages/app/data.db\r\n'},
        {'.gitignore': 'packages/*/logs/\n*.tmp\n!keep.tmp\n'},
        {'packages/.gitignore': 'app/cache/**/x.bin\n/data.db\n'},
        {'.gitignore': '**/app/src/logs\npackages/**/x.bin\n'},
        {'.gitignore': 'build/\n\\#note\n/packages/[^b]pp/a b   \n/packages/\\app/keep.tmp\n/\n'},
        {'.gitignore': '*\n!*/\n!*.db\n'},
        {'.gitignore': '/packages/app/*\n!/packages/app/src/\n'},
        {'.gitignore': 'data.db\n', 'packages/.gitignore': '!data.db\n', '.git/info/exclude': '/packages/app/logs\n'},
        {'.git/info/exclude': '\ufeffdata.db\nx.bin\n', 'packages/app/.gitignore': '!/cache/x.bin\n'},
        {'.gitignore': '/packages/other/\n/packages/app/src/**\n'},
    ],
)
def test_snapshot_holds_the_files_that_the_repository_around_the_workspace_does_not_ignore(
    tmp_path: Path, files: dict[str, str]
) -> None:
    repository, state = tmp_path / 'repository', tmp_path / 'store'
    project = repository / 'packages' / 'app'
    write_files(project, dict.fromkeys(NAMES, 'text\n'))
    run_git(repository, 'init', '-q')
    for name, content in files.items():
        (repository / name).parent.mkdir(exist_ok=True)
        (repository / name).write_text(content, encoding='utf-8', newline='')

    snapshot_id = asyncio.run(GitSnapshotStore(state).snapshot(project))

    expected = run_git(project, '-c', 'core.quotePath=false', 'ls-files', '--others', '--exclude-standard')
    assert sorted(list_snapshot(state, snapshot_id)) == sorted(expected.splitlines())


@pytest.mark.parametrize('rule', ['tmp/\n', '/tmp/*\n', '*\n', '**/app/\n'])
def test_snapshot_holds_a_project_in_an_ignored_folder(tmp_path: Path, rule: str) -> None:
    repository, state = tmp_path / 'repository', tmp_path / 'store'
    project = repository / 'tmp' / 'app'
    write_files(project, {'a.txt': 'one\n', 'b.log': 'one\n'})
    run_git(repository, 'init', '-q')
    write_files(repository, {'.gitignore': f'{rule}*.log\n'})

    snapshot_id = asyncio.run(GitSnapshotStore(state).snapshot(project))

    assert list_snapshot(state, snapshot_id) == ['a.txt']


def test_snapshot_follows_the_exclude_file_of_a_worktree_and_the_ignore_file_of_the_user(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    repository, project, state = tmp_path / 'repository', tmp_path / 'worktree', tmp_path / 'store'
    write_files(repository, {'a.txt': 'one\n'})
    run_git(repository, 'init', '-q')
    run_git(repository, 'add', '-A')
    run_git(repository, 'commit', '-qm', 'first')
    run_git(repository, 'worktree', 'add', '-q', str(project))
    write_files(repository, {'.git/info/exclude': '*.db\n'})
    write_files(tmp_path / 'home', {'git/ignore': '*.swp\n'})
    write_files(project, {'data.db': 'one\n', 'a.swp': 'one\n'})
    mocker.patch.dict('os.environ', {'XDG_CONFIG_HOME': str(tmp_path / 'home')})

    snapshot_id = asyncio.run(GitSnapshotStore(state).snapshot(project))

    assert list_snapshot(state, snapshot_id) == ['a.txt']


@pytest.mark.parametrize('ignore_file', ['repository/.gitignore', 'repository/project/.gitignore'])
def test_undo_keeps_a_file_that_the_rules_of_the_first_snapshot_ignore(tmp_path: Path, ignore_file: str) -> None:
    project = tmp_path / 'repository' / 'project'
    write_files(project, {'app.txt': 'one\n', '.env': 'KEY=1\n', 'folder/.gitignore': 'cache\n', 'folder/cache': '1\n'})
    run_git(tmp_path / 'repository', 'init', '-q')
    (tmp_path / ignore_file).write_text('.env\n')
    store = GitSnapshotStore(tmp_path / 'store')

    async def run() -> None:
        first = await store.snapshot(project)
        (tmp_path / ignore_file).write_text('')
        write_files(project, {'app.txt': 'two\n', 'new.txt': 'new\n', 'folder/.gitignore': ''})
        second = await store.snapshot(project)
        assert not {'.env', 'folder/cache'} & {*await store.diff(project, first, second)}
        write_files(project, {'.env': 'KEY=2\n'})
        third = await store.snapshot(project)

        plan = await plan_undo(store, root=project, snapshots=(*build_run(first, second), *build_run(second, third)))
        assert plan.conflicts == ()
        undone = await apply_undo(store, root=project, plan=plan)
        assert undone.skipped == ('.env',)
        assert {'app.txt', 'new.txt', 'folder/.gitignore'} <= {*undone.paths}
        assert '.env' not in undone.paths

    asyncio.run(run())

    files = read_files(project)
    assert (files['.env'], files['folder/cache'], files['app.txt']) == ('KEY=2\n', '1\n', 'one\n')
    assert 'new.txt' not in files


def test_a_new_rule_applies_to_the_index_of_a_former_process(tmp_path: Path) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'a.txt': 'one\n', 'data.db': 'one\n'})
    asyncio.run(GitSnapshotStore(state).snapshot(project))
    write_files(project, {'.gitignore': 'data.db\n'})

    snapshot_id = asyncio.run(GitSnapshotStore(state).snapshot(project))

    assert list_snapshot(state, snapshot_id) == ['.gitignore', 'a.txt']


def test_the_present_rules_apply_to_a_snapshot_without_rules(tmp_path: Path) -> None:
    project, state = tmp_path / 'project', tmp_path / 'store'
    write_files(project, {'a.txt': 'one\n'})
    store = GitSnapshotStore(state, ignore_patterns=('*.log',))

    async def run() -> None:
        snapshot_id = await store.snapshot(project)
        old = run_git(state / 'store.git', 'commit-tree', f'{snapshot_id}^{{tree}}', '-m', 'workspace snapshot').strip()
        write_files(project, {'b.txt': 'new\n', 'c.log': 'new\n'})
        assert await store.diff(project, old) == ('b.txt',)
        assert await store.restore(project, old, ('b.txt', 'c.log')) == ('c.log',)

    asyncio.run(run())

    assert read_files(project) == {'a.txt': 'one\n', 'c.log': 'new\n'}
