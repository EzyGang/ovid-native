import asyncio
import os
import shutil
from contextlib import chdir
from pathlib import Path

import pytest
from git_support import HostileRepository, isolate_git
from pytest_mock import MockerFixture

from ovid_native.discovery.git import GitFacts, read_git_facts, render_git_facts


PROGRAM = '<program>'
HOOKS = '<hooks>'


@pytest.fixture
def repository(tmp_path: Path, mocker: MockerFixture) -> HostileRepository:
    isolate_git(mocker)
    return HostileRepository(tmp_path / 'work' / 'repository')


@pytest.mark.parametrize(
    ('settings', 'started_by_git', 'withheld'),
    (
        ({'core.fsmonitor': PROGRAM}, True, False),
        ({'core.hooksPath': HOOKS}, True, False),
        ({'filter.evil.clean': PROGRAM}, True, True),
        ({'filter.evil.process': PROGRAM}, True, True),
        ({'gpg.program': PROGRAM, 'log.showSignature': 'true'}, True, True),
        ({'core.alternateRefsCommand': PROGRAM}, False, True),
        ({'core.pager': PROGRAM}, False, True),
        ({'core.sshCommand': PROGRAM}, False, False),
        ({'diff.external': PROGRAM}, False, True),
        ({'diff.evil.textconv': PROGRAM}, False, True),
    ),
    ids=lambda value: next(iter(value)) if isinstance(value, dict) else '',
)
def test_a_folder_without_trust_starts_no_configured_program(
    repository: HostileRepository, settings: dict[str, str], started_by_git: bool, withheld: bool
) -> None:
    hooks = repository.folder.parent / 'hooks'
    hooks.mkdir()
    shutil.copy(repository.program, hooks / 'post-index-change')
    paths = {PROGRAM: repository.program.as_posix(), HOOKS: hooks.as_posix()}
    repository.configure({name: paths.get(value, value) for name, value in settings.items()})

    facts = asyncio.run(read_git_facts(repository.folder, trusted=False))

    assert not repository.marker.exists()
    assert facts.branch == 'main'
    assert Path(facts.root or '').samefile(repository.folder)
    assert facts.status_withheld is withheld
    assert facts.status == (() if withheld else ('## main', ' M notes.txt'))
    assert len(facts.recent_commits) == (0 if withheld else 1)
    assert repository.is_started_by_plain_git() is started_by_git


def test_included_and_worktree_configuration_is_part_of_the_check(repository: HostileRepository) -> None:
    included = repository.folder / '.git' / 'included'
    included.write_text(f'[filter "evil"]\n\tclean = {repository.program.as_posix()}\n', encoding='utf-8')
    repository.configure({'include.path': 'included'})
    from_include = asyncio.run(read_git_facts(repository.folder, trusted=False))
    included.unlink()
    without_include = asyncio.run(read_git_facts(repository.folder, trusted=False))
    repository.configure({'extensions.worktreeConfig': 'true'})
    repository.run('config', '--worktree', 'filter.evil.clean', repository.program.as_posix())

    from_worktree = asyncio.run(read_git_facts(repository.folder, trusted=False))

    assert not repository.marker.exists()
    assert (from_include.status_withheld, without_include.status_withheld) == (True, False)
    assert from_worktree.status_withheld
    assert repository.is_started_by_plain_git()


def test_a_submodule_starts_no_program_and_a_new_commit_stays_visible(tmp_path: Path, mocker: MockerFixture) -> None:
    isolate_git(mocker)
    source = HostileRepository(tmp_path / 'source' / 'library')
    parent = HostileRepository(tmp_path / 'work' / 'repository')
    parent.run('submodule', '--quiet', 'add', source.folder.as_posix(), 'library')
    parent.run('commit', '-q', '-m', 'Add library')
    library = parent.folder / 'library'
    (library / 'notes.txt').write_text('changed\n', encoding='utf-8')
    program = parent.program.as_posix()
    parent.run('-C', 'library', 'config', 'core.fsmonitor', program)
    parent.run('-C', 'library', 'config', 'filter.evil.clean', program)
    parent.configure({'submodule.library.ignore': 'none'})

    changed = asyncio.run(read_git_facts(parent.folder, trusted=False))
    parent.run('-C', 'library', 'commit', '-q', '--allow-empty', '-m', 'Second commit')
    parent.marker.unlink(missing_ok=True)
    committed = asyncio.run(read_git_facts(parent.folder, trusted=False))

    assert not parent.marker.exists()
    assert ' M library' not in changed.status
    assert ' M library' in committed.status
    assert parent.is_started_by_plain_git()


def test_a_bare_repository_inside_a_clone_gives_no_facts(repository: HostileRepository) -> None:
    repository.enter_embedded_repository()

    facts = asyncio.run(read_git_facts(repository.folder, trusted=False))

    assert facts == GitFacts()
    assert not repository.marker.exists()
    assert repository.is_started_by_plain_git()


@pytest.mark.parametrize('trusted', (False, True))
def test_a_partial_clone_starts_no_fetch_program(repository: HostileRepository, trusted: bool) -> None:
    repository.configure(
        {
            'remote.origin.url': 'ssh://example.com/a.git',
            'remote.origin.promisor': 'true',
            'extensions.partialClone': 'origin',
            'core.sshCommand': repository.program.as_posix(),
        }
    )
    objects = repository.folder / '.git' / 'objects'
    for path in [path for path in objects.glob('??/*') if path.is_file()]:
        # Git makes its object files read-only, and Windows removes no read-only file.
        path.chmod(0o600)
        path.unlink()

    facts = asyncio.run(read_git_facts(repository.folder, trusted=trusted))

    assert not repository.marker.exists()
    assert facts.recent_commits == ()
    assert repository.is_started_by_plain_git()


def test_a_usual_repository_without_trust_gives_all_facts(repository: HostileRepository) -> None:
    repository.configure(
        {
            'branch.main.merge': 'refs/heads/main',
            'branch.main.vscode-merge-base': 'origin/main',
            'core.hooksPath': '.husky/_',
            'extensions.worktreeConfig': 'true',
            'lfs.https://example.com/a.git/info/lfs.locksverify': 'true',
            'remote.origin.fetch': '+refs/heads/*:refs/remotes/origin/*',
            'remote.origin.url': 'https://example.com/a.git',
            'user.email': 'dev@example.com',
        }
    )
    repository.run('commit', '-q', '--allow-empty', '-m', 'Second commit')

    facts = asyncio.run(read_git_facts(repository.folder, trusted=False))
    latest = asyncio.run(read_git_facts(repository.folder, trusted=False, max_commits=1))

    assert not facts.status_withheld
    assert facts.status == ('## main', ' M notes.txt')
    assert [commit.partition(' ')[2] for commit in facts.recent_commits] == ['Second commit', 'First commit']
    assert latest.recent_commits == facts.recent_commits[:1]


def test_rendered_facts_name_what_is_missing_and_limit_the_status() -> None:
    facts = GitFacts(
        root='/work', branch='main', status=('## main', ' M a.txt', ' M b.txt'), recent_commits=('1a2b First commit',)
    )
    withheld = GitFacts(root='/work', branch='main', status_withheld=True)

    assert render_git_facts(facts, max_status=2, status_title='Status:').splitlines() == [
        'Git repository root: /work',
        'Git branch: main',
        'Status:',
        '## main',
        ' M a.txt',
        '+1 more',
        'Recent commits:',
        '1a2b First commit',
    ]
    assert render_git_facts(withheld, withheld_text='Not known.').splitlines()[2:] == ['Not known.']
    assert render_git_facts(GitFacts()) == ''


def test_a_trusted_folder_gives_all_facts_through_its_own_filter(repository: HostileRepository) -> None:
    program = repository.program.as_posix()
    repository.configure(
        {'core.fsmonitor': program, 'gpg.program': program, 'log.showSignature': 'true', 'filter.evil.clean': 'cat'}
    )

    facts = asyncio.run(read_git_facts(repository.folder, trusted=True))

    assert not repository.marker.exists()
    assert facts.status == ('## main', ' M notes.txt')
    assert len(facts.recent_commits) == 1


def test_a_git_program_of_the_project_never_starts(repository: HostileRepository, mocker: MockerFixture) -> None:
    for name in ('git', 'git.bat'):
        shutil.copy(repository.program, repository.folder / name)
    local = os.pathsep.join(('', '.', str(repository.folder)))
    mocker.patch.dict(os.environ, {'PATH': os.pathsep.join((local, os.environ['PATH']))})

    with chdir(repository.folder):
        installed = asyncio.run(read_git_facts(repository.folder, trusted=True))
        mocker.patch.dict(os.environ, {'PATH': local})
        missing = asyncio.run(read_git_facts(repository.folder, trusted=True))

    assert not repository.marker.exists()
    assert installed.branch == 'main'
    assert missing == GitFacts()


def test_a_git_program_that_cannot_start_gives_no_facts(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch('asyncio.create_subprocess_exec', side_effect=PermissionError('git'))

    assert asyncio.run(read_git_facts(tmp_path, trusted=True)) == GitFacts()


def test_hung_git_is_stopped_at_the_timeout(tmp_path: Path, mocker: MockerFixture) -> None:
    hung = asyncio.Event()
    process = mocker.Mock(
        communicate=mocker.AsyncMock(side_effect=hung.wait),
        kill=mocker.Mock(side_effect=ProcessLookupError),
        wait=mocker.AsyncMock(return_value=-9),
    )
    mocker.patch('asyncio.create_subprocess_exec', new=mocker.AsyncMock(return_value=process))

    facts = asyncio.run(read_git_facts(tmp_path, trusted=False, timeout_seconds=0.01))

    assert process.kill.call_count == 3
    assert process.wait.await_count == 3
    assert facts == GitFacts()
