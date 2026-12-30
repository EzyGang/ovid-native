from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from threading import Lock

from ovid_native.discovery.programs import find_program
from ovid_native.execution import run_native
from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.ignore import read_outer_rules
from ovid_native.snapshots.indexes import prepare_index_folder
from ovid_native.snapshots.rules import SnapshotRules, find_unknown_paths
from ovid_native.snapshots.runner import GitRunner


DEFAULT_IGNORE_PATTERNS = (
    '.git/',
    'node_modules/',
    '.venv/',
    'venv/',
    '__pycache__/',
    '*.pyc',
    '.pytest_cache/',
    '.mypy_cache/',
    '.ruff_cache/',
    '.DS_Store',
)


class GitSnapshotStore:
    """Keep the snapshots of many workspaces as commits in one bare repository, apart from the project repository.

    Each workspace has its own ref, and each process has its own index of it, so the stat cache of the index keeps
    `add -A` incremental. The snapshots of a workspace are one line of commits, so `git gc` keeps all of them.
    A cancelled call waits for its Git process, because a Git process that continues would lock the index of the next
    call.
    """

    def __init__(
        self,
        folder: Path,
        *,
        excluded_folders: Sequence[Path] = (),
        ignore_patterns: Sequence[str] = DEFAULT_IGNORE_PATTERNS,
        author_name: str = 'Agent',
        author_email: str = 'snapshots@agent.invalid',
        message: str = 'workspace snapshot',
        ref_prefix: str = 'refs/snapshots',
    ) -> None:
        self._git = GitRunner(folder.resolve(), author_name=author_name, author_email=author_email)
        self._excluded = (folder, *excluded_folders)
        self._ignore_text = ''.join(f'{pattern}\n' for pattern in ignore_patterns)
        self._message = message
        self._ref_prefix = ref_prefix
        self._lock = Lock()
        self._rules: dict[Path, str] = {}

    def is_available(self, root: Path) -> bool:
        return find_program('git', outside=root) is not None

    async def snapshot(self, root: Path) -> str:
        return await self._run_operation(root, self._snapshot_sync)

    async def diff(self, root: Path, old: str, new: str | None = None) -> tuple[str, ...]:
        return await self._run_operation(root, lambda workspace: self._diff_sync(workspace, old, new))

    async def restore(self, root: Path, snapshot_id: str, paths: Sequence[str]) -> tuple[str, ...]:
        if not paths:
            return ()

        return await self._run_operation(root, lambda workspace: self._restore_sync(workspace, snapshot_id, paths))

    async def _run_operation[Result](self, root: Path, operation: Callable[[Path], Result]) -> Result:
        def run() -> Result:
            with self._lock:
                workspace = root.resolve()
                self._prepare(workspace)
                return operation(workspace)

        try:
            return await run_native(run)
        except OSError as error:
            raise SnapshotError(f'Snapshot files are not accessible: {error}') from error

    def _prepare(self, root: Path) -> None:
        self._git.prepare_repository(root, ignore_text=self._ignore_text)
        folder = self._git.get_index_folder(root)
        rules = f'{self._ignore_text}{read_outer_rules(root)}'
        is_new = root not in self._rules or not folder.exists()
        if is_new:
            prepare_index_folder(folder)
        if is_new or self._rules[root] != rules:
            (folder / 'ignore').write_bytes(rules.encode(errors='surrogateescape'))
            self._rules[root] = rules
        if is_new:
            # Git keeps an ignored file that a former index holds, but the rules can be newer than that index.
            ignored = self._git.run(root, 'ls-files', '--cached', '--ignored', '--exclude-standard', '-z')
            self._git.run(root, 'update-index', '--force-remove', '-z', '--stdin', stdin=ignored)

    def _snapshot_sync(self, root: Path) -> str:
        self._add_files(root)
        message = f'{self._message}\n\n{SnapshotRules(self._rules[root]).render()}'
        tree = self._git.run(root, 'write-tree').strip()
        ref = f'{self._ref_prefix}/{self._git.get_workspace_key(root)}'
        read_last = ('for-each-ref', '--format=%(objectname) %(tree) %(contents)', ref)
        last = self._git.run(root, *read_last)

        while last.partition(' ')[2].strip() != f'{tree} {message}':
            previous = last.partition(' ')[0]
            parents = ('-p', previous) if previous else ()
            commit = self._git.run(root, 'commit-tree', tree, *parents, '-F', '-', stdin=message).strip()
            try:
                # With an empty old value, Git creates the ref only when it does not exist.
                self._git.run(root, 'update-ref', ref, commit, previous)
                return commit
            except SnapshotError:
                # Another process can add its snapshot at the same time.
                present = self._git.run(root, *read_last)
                if present == last:
                    raise
                last = present

        return last.partition(' ')[0]

    def _diff_sync(self, root: Path, old: str, new: str | None) -> tuple[str, ...]:
        if new is None:
            self._add_files(root)
        revisions = ('--cached', '--end-of-options', old) if new is None else ('--end-of-options', old, new)
        output = self._git.run(root, 'diff', '--name-status', '-z', '--no-renames', *revisions, '--')
        fields = output.split('\0')
        changes = dict(zip(fields[1::2], fields[::2], strict=False))
        if not changes:
            return ()

        unknown = self._find_unknown(root, old, [path for path, status in changes.items() if status == 'A'])

        return tuple(path for path in changes if path not in unknown)

    def _restore_sync(self, root: Path, snapshot_id: str, paths: Sequence[str]) -> tuple[str, ...]:
        listed = self._git.run(root, 'ls-tree', '-r', '-z', '--name-only', '--end-of-options', snapshot_id)
        present = {*listed.split('\0')}.intersection(paths)
        skipped = self._find_unknown(root, snapshot_id, [path for path in paths if path not in present])

        # The removal comes first, because a removed file can have the name of a restored folder, and the reverse.
        for path in paths:
            target = root / path
            # A snapshot holds no file behind a symbolic link, so such a target is a file outside the snapshot.
            is_removed = path not in present and path not in skipped
            if is_removed and target.parent.is_dir() and target.parent.resolve() == target.parent:
                target.unlink(missing_ok=True)

        if present:
            options = ('--pathspec-from-file=-', '--pathspec-file-nul')
            names = '\0'.join(sorted(present))
            self._git.run(root, '--literal-pathspecs', 'checkout', snapshot_id, *options, stdin=names)

        return tuple(sorted(skipped))

    def _find_unknown(self, root: Path, snapshot_id: str, absent: Sequence[str]) -> Collection[str]:
        return find_unknown_paths(self._git, root, snapshot_id, absent, present_rules=self._rules[root])

    def _add_files(self, root: Path) -> None:
        """Bring the index up to date without a Git process in a nested repository.

        `add` runs `git status` in each nested repository of the index, and that process obeys the configuration of
        the nested repository, with its filters, hooks and file monitor. `update-index` only reads its present commit.
        """
        folders = (folder.resolve() for folder in self._excluded)
        excluded = [folder.relative_to(root).as_posix() for folder in folders if folder.is_relative_to(root)]
        entries = self._git.run(root, 'ls-files', '--stage', '-z').split('\0')
        nested = [entry.partition('\t')[2] for entry in entries if entry.startswith('160000 ')]

        pathspecs = ('.', *(f':(exclude,literal){path}' for path in (*excluded, *nested)))
        options = ('--pathspec-from-file=-', '--pathspec-file-nul')
        self._git.run(root, 'add', '-A', *options, stdin='\0'.join(pathspecs))
        if nested:
            self._git.run(root, 'update-index', '--add', '--remove', '-z', '--stdin', stdin='\0'.join(nested))
