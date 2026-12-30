import json
from collections.abc import Collection, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

from ovid_native.snapshots.runner import GitRunner, read_git_output


_PREFIX = 'Snapshot-Rules: '


class SnapshotRules(NamedTuple):
    """What a snapshot does not hold, because an absent file is not always a file that did not exist.

    `ignored` has the ignore rules from outside the workspace. `skipped` has the files and folders that Git could not
    read. The message of the snapshot commit keeps both.
    """

    ignored: str
    skipped: tuple[str, ...] = ()

    def render(self) -> str:
        return f'{_PREFIX}{json.dumps(self._asdict())}'


def find_unknown_paths(
    git: GitRunner, root: Path, snapshot_id: str, absent: Sequence[str], *, present_rules: str
) -> Collection[str]:
    """Return the locations whose state in the snapshot is unknown.

    They are the skipped files and folders, and each of the `absent` paths that the ignore rules of the snapshot match.
    A snapshot of version 0.3.1 has no rules in its message, so `present_rules` apply to it.
    """
    _, found, text = git.run(root, 'cat-file', 'commit', snapshot_id).rpartition(f'\n{_PREFIX}')
    rules = SnapshotRules(**json.loads(text)) if found else SnapshotRules(present_rules)
    if not absent:
        return rules.skipped

    with TemporaryDirectory(dir=git.folder) as temporary:
        files, ignored = Path(temporary, 'files'), Path(temporary, 'ignore')
        files.mkdir()
        ignored.write_bytes(rules.ignored.encode(errors='surrogateescape'))
        _write_ignore_files(git, root, snapshot_id, files)
        matched = git.call(
            root,
            *('-c', f'core.excludesFile={ignored}', '-C', str(files)),
            *('check-ignore', '--no-index', '-z', '--stdin'),
            stdin='\0'.join(absent),
            variables={'GIT_WORK_TREE': str(files)},
        )

    # Status 1 tells that no path matches.
    return {*rules.skipped, *read_git_output(matched, accepted=(0, 1)).split('\0')} - {''}


def read_modes(entries: str) -> dict[str, str]:
    """Map each path to its Git mode, from the output of `ls-files --stage -z` or `ls-tree -r -z`."""
    return {entry.partition('\t')[2]: entry.partition(' ')[0] for entry in entries.split('\0') if entry}


def _write_ignore_files(git: GitRunner, root: Path, snapshot_id: str, folder: Path) -> None:
    """Write the `.gitignore` files of the snapshot into a folder. Git does not follow one that is a symbolic link."""
    modes = read_modes(git.run(root, 'ls-tree', '-r', '-z', '--end-of-options', snapshot_id))
    names = [path for path, mode in modes.items() if Path(path).name == '.gitignore' and mode.startswith('100')]
    index = {'GIT_INDEX_FILE': f'{folder}.index'}
    read_git_output(git.call(root, 'read-tree', snapshot_id, variables=index))
    options = ('-z', '--stdin', f'--prefix={folder.as_posix()}/')
    read_git_output(git.call(root, 'checkout-index', *options, stdin='\0'.join(names), variables=index))
