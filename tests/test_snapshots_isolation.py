import asyncio
import os
import subprocess
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.git import GitSnapshotStore


def run_git(folder: Path, *arguments: str) -> None:
    identity = ('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid')
    subprocess.run(('git', *identity, *arguments), cwd=folder, check=True, capture_output=True)


def create_repository(folder: Path) -> None:
    folder.mkdir(parents=True)
    (folder / 'f.txt').write_text('one\n')
    (folder / '.gitattributes').write_text('* filter=evil diff=evil\n')
    run_git(folder, 'init', '-q')
    run_git(folder, 'add', '-A')
    run_git(folder, 'commit', '-qm', 'first')


def configure_programs(folder: Path, git_folder: Path, markers: Path) -> None:
    def build_command(name: str) -> str:
        return f'touch "{(markers / f"{folder.name}-{name}").as_posix()}"; cat'

    for key in ('core.fsmonitor', 'filter.evil.clean', 'filter.evil.smudge', 'diff.evil.textconv', 'diff.external'):
        run_git(folder, 'config', key, build_command(key))
    for hook in ('post-index-change', 'post-checkout', 'reference-transaction', 'pre-commit'):
        write_hook(git_folder / 'hooks' / hook, build_command(hook))


def write_hook(path: Path, command: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\n{command}\n', newline='\n')
    path.chmod(0o755)


@pytest.mark.parametrize('git_file', [False, True])
def test_no_program_of_the_project_or_of_a_nested_repository_runs(tmp_path: Path, git_file: bool) -> None:
    project, markers = tmp_path / 'project', tmp_path / 'markers'
    nested, nested_git = project / 'nested', project / 'nested' / '.git'
    markers.mkdir()
    create_repository(project)
    create_repository(nested)
    if git_file:
        nested_git = nested_git.rename(project / '.git' / 'nested')
        (nested / '.git').write_text('gitdir: ../.git/nested\n')
    (project / '.gitmodules').write_text('[submodule "nested"]\n\tpath = nested\n\turl = ./nested\n\tignore = none\n')
    store = GitSnapshotStore(tmp_path / 'store')

    async def run() -> tuple[str, ...]:
        before = await store.snapshot(project)
        (nested / 'f.txt').write_text('two\n')
        run_git(nested, 'commit', '-qam', 'second')
        configure_programs(project, project / '.git', markers)
        configure_programs(nested, nested_git, markers)
        (project / 'f.txt').write_text('two\n')
        (nested / 'f.txt').write_text('three\n')
        (nested / 'new.txt').write_text('new\n')
        changed = await store.diff(project, before, await store.snapshot(project))
        assert await store.diff(project, before) == changed
        await store.restore(project, before, changed)
        return changed

    changed = asyncio.run(run())

    assert changed == ('f.txt', 'nested')
    assert (project / 'f.txt').read_text() == 'one\n'
    assert (nested / 'f.txt').read_text() == 'three\n'
    assert list(markers.iterdir()) == []


def test_snapshot_follows_a_nested_repository_that_goes_away(tmp_path: Path) -> None:
    project, nested = tmp_path / 'project', tmp_path / 'project' / 'nested'
    create_repository(nested)
    store = GitSnapshotStore(tmp_path / 'store')

    async def run() -> None:
        before = await store.snapshot(project)
        nested.rename(tmp_path / 'moved')
        removed = await store.snapshot(project)
        assert await store.diff(project, before, removed) == ('nested',)

        (tmp_path / 'moved').rename(nested)
        assert await store.diff(project, before) == ()

        nested.rename(tmp_path / 'moved')
        nested.write_text('file\n')
        await store.restore(project, removed, await store.diff(project, removed))
        assert not nested.exists()

    asyncio.run(run())


def test_git_program_of_the_project_does_not_run(tmp_path: Path, mocker: MockerFixture) -> None:
    project, marker = tmp_path / 'project', tmp_path / 'marker'
    program = project / ('git.bat' if os.name == 'nt' else 'git')
    write_hook(program, f'echo ran > "{marker}"')
    store = GitSnapshotStore(tmp_path / 'store')

    async def run() -> None:
        mocker.patch.dict('os.environ', {'PATH': os.pathsep.join((str(project), '.', os.environ['PATH']))})
        assert store.is_available(project)
        assert await store.diff(project, await store.snapshot(project)) == ()

        mocker.patch.dict('os.environ', {'PATH': str(project)})
        assert not store.is_available(project)
        with pytest.raises(SnapshotError, match='Git is not available'):
            await store.snapshot(project)

    asyncio.run(run())

    assert not marker.exists()


def test_git_variables_of_the_user_do_not_reach_the_store(tmp_path: Path, mocker: MockerFixture) -> None:
    project, markers, templates = tmp_path / 'project', tmp_path / 'markers', tmp_path / 'templates'
    project.mkdir()
    markers.mkdir()
    (project / 'a.txt').write_text('one\n')
    for hook in ('post-index-change', 'reference-transaction', 'post-checkout'):
        write_hook(templates / 'hooks' / hook, f'touch "{(markers / hook).as_posix()}"')
    mocker.patch.dict(
        'os.environ',
        {
            'GIT_TEMPLATE_DIR': str(templates),
            'GIT_CONFIG_COUNT': '1',
            'GIT_CONFIG_KEY_0': 'core.fsmonitor',
            'GIT_CONFIG_VALUE_0': f'touch "{(markers / "fsmonitor").as_posix()}"; false',
            'GIT_LITERAL_PATHSPECS': '1',
            'GIT_OBJECT_DIRECTORY': str(tmp_path / 'objects'),
            'GIT_TRACE': str(tmp_path / 'trace'),
        },
    )
    store = GitSnapshotStore(project / 'store')

    async def run() -> None:
        before = await store.snapshot(project)
        (project / 'a.txt').write_text('two\n')
        assert await store.diff(project, before) == ('a.txt',)
        await store.restore(project, before, ('a.txt',))

    asyncio.run(run())

    assert (project / 'a.txt').read_text() == 'one\n'
    assert list(markers.iterdir()) == []
    assert not (tmp_path / 'objects').exists()
    assert not (tmp_path / 'trace').exists()
