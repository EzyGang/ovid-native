import hashlib
import os
import subprocess
import time
from collections.abc import Container, Mapping
from pathlib import Path

from ovid_native.discovery.programs import find_program
from ovid_native.snapshots.errors import SnapshotError


class GitRunner:
    """Run Git in the bare repository of the snapshots, for one workspace at a time.

    Git uses the configuration of this repository only, and runs no hooks.
    """

    def __init__(self, folder: Path, *, author_name: str, author_email: str) -> None:
        self.folder = folder
        self._repository = folder / 'store.git'
        self._author = {
            'GIT_AUTHOR_NAME': author_name,
            'GIT_AUTHOR_EMAIL': author_email,
            'GIT_COMMITTER_NAME': author_name,
            'GIT_COMMITTER_EMAIL': author_email,
        }

    @staticmethod
    def get_workspace_key(root: Path) -> str:
        return hashlib.sha256(str(root).encode()).hexdigest()[:16]

    def get_index_folder(self, root: Path) -> Path:
        """Return the folder with the index and the ignore file of this process for the workspace."""
        return self.folder / 'indexes' / f'{self.get_workspace_key(root)}.{os.getpid()}'

    def prepare_repository(self, root: Path, *, ignore_text: str) -> None:
        """Create the repository when it is missing. `ignore_text` has the rules for each workspace."""
        git = self._find_git(root)
        exclude_file, head = self._repository / 'info' / 'exclude', self._repository / 'HEAD'
        for folder in (self.folder, self.folder / 'indexes', exclude_file.parent):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not exclude_file.exists() or exclude_file.read_text(encoding='utf-8') != ignore_text:
            exclude_file.write_text(ignore_text, encoding='utf-8')
        if head.exists():
            return

        created = self._start(git, self.folder, {}, 'init', '-q', '--bare', str(self._repository))
        # Another process can create the repository at the same time, and then it holds the lock of the configuration.
        deadline = time.monotonic() + 1
        while created.returncode != 0 and not head.exists():
            if time.monotonic() > deadline:
                raise build_git_error(created)
            time.sleep(0.01)

    def run(self, root: Path, *arguments: str, stdin: str = '') -> str:
        """Return the output of a Git command. A path that is not UTF-8 has surrogate characters."""
        return read_git_output(self.call(root, *arguments, stdin=stdin))

    def call(
        self, root: Path, *arguments: str, stdin: str = '', variables: Mapping[str, str] | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        """Run a Git command that can fail. Lists of paths go to `stdin`, because Windows limits a command line."""
        folder = self.get_index_folder(root)
        workspace = {'GIT_WORK_TREE': str(root), 'GIT_INDEX_FILE': str(folder / 'index'), **(variables or {})}
        options = ('-c', f'core.excludesFile={folder / "ignore"}')

        return self._start(self._find_git(root), root, workspace, *options, *arguments, stdin=stdin)

    @staticmethod
    def _find_git(root: Path) -> Path:
        git = find_program('git', outside=root)
        if git is None:
            raise SnapshotError('Git is not available')

        return git

    def _start(
        self, git: Path, cwd: Path, variables: Mapping[str, str], *arguments: str, stdin: str = ''
    ) -> subprocess.CompletedProcess[bytes]:
        inherited = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
        environment = {
            **inherited,
            'GIT_DIR': str(self._repository),
            'GIT_CONFIG_GLOBAL': os.devnull,
            'GIT_CONFIG_NOSYSTEM': '1',
            # The store reads some messages of Git, so they must not be translated.
            'LC_ALL': 'C',
            **self._author,
            **variables,
        }
        # Two processes can update the ref of a workspace at the same time.
        options = ('-c', f'core.hooksPath={os.devnull}', '-c', 'core.filesRefLockTimeout=5000')

        return subprocess.run(
            (str(git), *options, *arguments),
            cwd=cwd,
            env=environment,
            input=stdin.encode(errors='surrogateescape'),
            capture_output=True,
            check=False,
        )


def read_git_output(completed: subprocess.CompletedProcess[bytes], *, accepted: Container[int] = (0,)) -> str:
    if completed.returncode not in accepted:
        raise build_git_error(completed)

    return completed.stdout.decode(errors='surrogateescape')


def build_git_error(completed: subprocess.CompletedProcess[bytes]) -> SnapshotError:
    """Build the error with the first messages of Git, because Git can write one message for each file."""
    return SnapshotError(f'Git failed: {completed.stderr.decode(errors="replace").strip()[:1000]}')
