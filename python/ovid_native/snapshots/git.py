import hashlib
import os
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

from ovid_native.discovery.programs import find_program
from ovid_native.execution import run_native
from ovid_native.snapshots.errors import SnapshotError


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

    Each workspace has its own ref and its own index, so the stat cache of the index keeps `add -A` incremental.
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
        self._folder = folder
        self._repository = folder / 'store.git'
        self._excluded = (folder, *excluded_folders)
        self._ignore_text = ''.join(f'{pattern}\n' for pattern in ignore_patterns)
        self._author_name = author_name
        self._author_email = author_email
        self._message = message
        self._ref_prefix = ref_prefix

    def is_available(self, root: Path) -> bool:
        return find_program('git', outside=root) is not None

    async def snapshot(self, root: Path) -> str:
        return await self._run_operation(lambda: self._snapshot_sync(root))

    async def diff(self, root: Path, old: str, new: str | None = None) -> tuple[str, ...]:
        return await self._run_operation(lambda: self._diff_sync(root, old, new))

    async def restore(self, root: Path, snapshot_id: str, paths: Sequence[str]) -> None:
        if paths:
            await self._run_operation(lambda: self._restore_sync(root, snapshot_id, paths))

    @staticmethod
    async def _run_operation[Result](operation: Callable[[], Result]) -> Result:
        try:
            return await run_native(operation)
        except OSError as error:
            raise SnapshotError(f'Snapshot files are not accessible: {error}') from error

    def _snapshot_sync(self, root: Path) -> str:
        self._add_files(root)
        tree = self._run_git(root, 'write-tree').strip()
        commit = self._run_git(root, 'commit-tree', tree, '-m', self._message).strip()
        self._run_git(root, 'update-ref', f'{self._ref_prefix}/{self._get_workspace_key(root)}', commit)

        return commit

    def _diff_sync(self, root: Path, old: str, new: str | None) -> tuple[str, ...]:
        if new is None:
            self._add_files(root)
        revisions = ('--cached', '--end-of-options', old) if new is None else ('--end-of-options', old, new)
        output = self._run_git(root, 'diff', '--name-only', '-z', '--no-renames', *revisions, '--')

        return tuple(path for path in output.split('\0') if path)

    def _restore_sync(self, root: Path, snapshot_id: str, paths: Sequence[str]) -> None:
        listed = self._run_git(
            root,
            *('--literal-pathspecs', 'ls-tree', '-r', '-z', '--name-only', '--end-of-options', snapshot_id),
            *('--', *paths),
        )
        present = {path for path in listed.split('\0') if path}

        # The removal comes first, because a removed file can have the name of a restored folder, and the reverse.
        workspace = root.resolve()
        for path in paths:
            target = workspace / path
            # A snapshot holds no file behind a symbolic link, so such a target is a file outside the snapshot.
            if path not in present and target.parent.is_dir() and target.parent.resolve() == target.parent:
                target.unlink(missing_ok=True)

        if present:
            self._run_git(root, '--literal-pathspecs', 'checkout', snapshot_id, '--', *sorted(present))

    def _add_files(self, root: Path) -> None:
        """Bring the index up to date without a Git process in a nested repository.

        `add` runs `git status` in each nested repository of the index, and that process obeys the configuration of
        the nested repository, with its filters, hooks and file monitor. `update-index` only reads its present commit.
        """
        workspace = root.resolve()
        folders = (folder.resolve() for folder in self._excluded)
        excluded = [folder.relative_to(workspace).as_posix() for folder in folders if folder.is_relative_to(workspace)]
        entries = self._run_git(root, 'ls-files', '--stage', '-z').split('\0')
        nested = [entry.partition('\t')[2] for entry in entries if entry.startswith('160000 ')]

        self._run_git(root, 'add', '-A', '--', '.', *(f':(exclude,literal){path}' for path in (*excluded, *nested)))
        if nested:
            self._run_git(root, 'update-index', '--add', '--remove', '--', *nested)

    @staticmethod
    def _get_workspace_key(root: Path) -> str:
        return hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]

    def _run_git(self, root: Path, *arguments: str) -> str:
        git = find_program('git', outside=root)
        if git is None:
            raise SnapshotError('Git is not available')

        self._prepare_repository(git)
        index = self._folder / 'indexes' / self._get_workspace_key(root)

        return self._run_process(git, root, {'GIT_WORK_TREE': str(root), 'GIT_INDEX_FILE': str(index)}, *arguments)

    def _prepare_repository(self, git: Path) -> None:
        exclude_file = self._repository / 'info' / 'exclude'
        for folder in (self._folder, self._folder / 'indexes', exclude_file.parent):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not exclude_file.exists() or exclude_file.read_text(encoding='utf-8') != self._ignore_text:
            exclude_file.write_text(self._ignore_text, encoding='utf-8')
        if not (self._repository / 'HEAD').exists():
            self._run_process(git, self._folder, {}, 'init', '-q', '--bare', str(self._repository))

    def _run_process(self, git: Path, cwd: Path, variables: dict[str, str], *arguments: str) -> str:
        """Run Git with the configuration of the snapshot repository only, and without hooks."""
        inherited = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
        environment = {
            **inherited,
            'GIT_DIR': str(self._repository),
            'GIT_CONFIG_GLOBAL': os.devnull,
            'GIT_CONFIG_NOSYSTEM': '1',
            'GIT_AUTHOR_NAME': self._author_name,
            'GIT_AUTHOR_EMAIL': self._author_email,
            'GIT_COMMITTER_NAME': self._author_name,
            'GIT_COMMITTER_EMAIL': self._author_email,
            **variables,
        }
        completed = subprocess.run(
            (str(git), '-c', f'core.hooksPath={os.devnull}', *arguments),
            cwd=cwd,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
        if completed.returncode != 0:
            raise SnapshotError(f'Git failed: {completed.stderr.decode(errors="replace").strip()}')

        return completed.stdout.decode(errors='surrogateescape')
