import asyncio
import os
from asyncio.subprocess import DEVNULL, PIPE
from contextlib import suppress
from pathlib import Path

from ovid_core.models import BaseModel

from ovid_native.discovery.programs import find_program


# With the options of `_run_git`, no setting in these two sets can start a program in `git status` or `git log`.
# `core.fsmonitor` and `core.hooksPath` have a fixed value there, and only a network call starts `core.sshCommand` or a
# credential helper. A section name covers all of its settings.
_SAFE_SECTIONS = frozenset({'advice', 'branch', 'color', 'gitbutler', 'gitflow', 'user'})
_SAFE_SETTINGS = frozenset(
    """
    commit.gpgsign core.abbrev core.autocrlf core.bare core.checkstat core.commitgraph core.compression core.eol
    core.excludesfile core.filemode core.fscache core.fsmonitor core.hidedotfiles core.hookspath core.ignorecase
    core.logallrefupdates core.longpaths core.precomposeunicode core.preloadindex core.protecthfs core.protectntfs
    core.quotepath core.repositoryformatversion core.safecrlf core.sharedrepository core.sparsecheckout
    core.sparsecheckoutcone core.splitindex core.sshcommand core.symlinks core.trustctime core.untrackedcache
    core.whitespace core.worktree credential.helper credential.username extensions.objectformat
    extensions.partialclone extensions.refstorage extensions.relativeworktrees extensions.worktreeconfig fetch.prune
    gc.auto gpg.format http.extraheader include.path includeif.path index.sparse index.threads index.version
    init.defaultbranch lfs.access lfs.locksverify lfs.repositoryformatversion maintenance.auto maintenance.strategy
    merge.conflictstyle merge.ff pull.ff pull.rebase push.autosetupremote push.default push.followtags
    rebase.autosquash rebase.autostash remote.fetch remote.gh-resolved remote.mirror remote.partialclonefilter
    remote.promisor remote.prune remote.push remote.pushurl remote.tagopt remote.url rerere.enabled
    status.showuntrackedfiles submodule.active submodule.branch submodule.fetchjobs submodule.ignore
    submodule.recurse submodule.url tag.gpgsign
    """.split()
)


class GitFacts(BaseModel):
    """`status` has the lines of `git status --porcelain=v1 -b`. `status_withheld` tells that a program could start."""

    root: str | None = None
    branch: str | None = None
    status_withheld: bool = False
    status: tuple[str, ...] = ()
    recent_commits: tuple[str, ...] = ()


async def read_git_facts(
    folder: Path, *, trusted: bool, max_commits: int = 5, timeout_seconds: float = 2.0
) -> GitFacts:
    """Without trust, withhold the status and the commits when the repository configuration can start a program.

    `timeout_seconds` limits each Git process. A fact that Git does not give in time is empty.
    """
    root, branch, readable = await asyncio.gather(
        _run_git(folder, 'rev-parse', '--show-toplevel', timeout_seconds=timeout_seconds),
        read_git_branch(folder, timeout_seconds=timeout_seconds),
        _can_read_status(folder, trusted=trusted, timeout_seconds=timeout_seconds),
    )
    if root is None or not readable:
        return GitFacts(root=root, branch=branch, status_withheld=root is not None)

    # The check does not read the configuration of a submodule, and Git reads the changed files there with it.
    submodules = () if trusted else ('--ignore-submodules=dirty',)
    status, log = await asyncio.gather(
        _run_git(folder, 'status', '--porcelain=v1', '-b', *submodules, timeout_seconds=timeout_seconds),
        _run_git(folder, 'log', f'-{max_commits}', '--oneline', '--no-color', timeout_seconds=timeout_seconds),
    )
    return GitFacts(
        root=root,
        branch=branch,
        status=tuple((status or '').splitlines()),
        recent_commits=tuple((log or '').splitlines()),
    )


def render_git_facts(
    facts: GitFacts,
    *,
    max_status: int = 20,
    status_title: str = 'Git status at the start of this run (porcelain v1):',
    withheld_text: str = (
        'Git status: not read, because this folder is not trusted and its Git configuration can start programs.'
    ),
) -> str:
    """Return the text for the model, or an empty text without facts. It shows the first `max_status` status lines."""
    lines: list[str] = []
    if facts.root:
        lines.append(f'Git repository root: {facts.root}')
    if facts.branch:
        lines.append(f'Git branch: {facts.branch}')
    if facts.status_withheld:
        lines.append(withheld_text)
    if facts.status:
        lines += (status_title, *facts.status[:max_status])
    if len(facts.status) > max_status:
        lines.append(f'+{len(facts.status) - max_status} more')
    if facts.recent_commits:
        lines += ('Recent commits:', *facts.recent_commits)

    return '\n'.join(lines)


async def read_git_branch(folder: Path, *, timeout_seconds: float = 2.0) -> str | None:
    """Return the name of the current branch. This call starts no program of the repository."""
    return await _run_git(folder, 'rev-parse', '--abbrev-ref', 'HEAD', timeout_seconds=timeout_seconds)


async def _can_read_status(folder: Path, *, trusted: bool, timeout_seconds: float) -> bool:
    if trusted:
        return True
    output = await _run_git(folder, 'config', '--list', '--show-scope', '-z', timeout_seconds=timeout_seconds)
    if output is None:
        return False

    fields = output.split('\0')
    return all(
        _is_safe_setting(entry.partition('\n')[0])
        for scope, entry in zip(fields[::2], fields[1::2], strict=False)
        if scope not in ('system', 'global', 'command')
    )


def _is_safe_setting(name: str) -> bool:
    section = name.partition('.')[0]
    return section in _SAFE_SECTIONS or f'{section}.{name.rpartition(".")[2]}' in _SAFE_SETTINGS


async def _run_git(folder: Path, *arguments: str, timeout_seconds: float) -> str | None:
    program = find_program('git', outside=folder)
    if program is None:
        return None

    options = (
        'core.fsmonitor=false',
        f'core.hooksPath={os.devnull}',
        'log.showSignature=false',
        # A cloned repository can contain a folder that is a bare repository with its own configuration.
        'safe.bareRepository=explicit',
    )
    try:
        process = await asyncio.create_subprocess_exec(
            program,
            '--no-pager',
            *(part for option in options for part in ('-c', option)),
            *arguments,
            cwd=folder,
            env={
                **os.environ,
                'GIT_OPTIONAL_LOCKS': '0',
                # A partial clone fetches a missing object with programs that the repository configures.
                'GIT_NO_LAZY_FETCH': '1',
                'GIT_ALLOW_PROTOCOL': 'none',
            },
            stdin=DEVNULL,
            stdout=PIPE,
            stderr=DEVNULL,
        )
    except OSError:
        return None

    try:
        async with asyncio.timeout(timeout_seconds):
            stdout, _ = await process.communicate()
    except TimeoutError:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        return None

    if process.returncode != 0:
        return None
    return stdout.decode(errors='replace').strip() or None
