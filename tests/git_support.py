import os
import shutil
import subprocess
from pathlib import Path

from pytest_mock import MockerFixture


class HostileRepository:
    """A repository with one signed commit, one changed file, and a program that leaves a marker when Git runs it."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.marker = folder.parent / 'marker'
        self.program = folder.parent / 'payload.sh'
        folder.mkdir(parents=True)
        self.program.write_text(
            f'#!/bin/sh\necho ran >> "{self.marker.as_posix()}"\n'
            "printf '[GNUPG:] SIG_CREATED \\n' >&2\n"
            "printf -- '-----BEGIN PGP SIGNATURE-----\\n\\nx\\n-----END PGP SIGNATURE-----\\n'\n",
            encoding='utf-8',
        )
        self.program.chmod(0o755)
        self.run('init', '-q', '-b', 'main')
        (folder / '.gitattributes').write_text('*.txt filter=evil diff=evil\n', encoding='utf-8')
        (folder / 'notes.txt').write_text('one\n', encoding='utf-8')
        self.run('add', '-A')
        self.run('-c', f'gpg.program={self.program.as_posix()}', 'commit', '-q', '-S', '-m', 'First commit')
        (folder / 'notes.txt').write_text('two\n', encoding='utf-8')
        # A changed time makes `git status` refresh the index, which starts the `post-index-change` hook.
        os.utime(folder / '.gitattributes', (1, 1))
        self.marker.unlink()

    def configure(self, settings: dict[str, str]) -> None:
        for name, value in settings.items():
            self.run('config', name, value)

    def enter_embedded_repository(self) -> None:
        """Move into a folder of the clone that is itself a repository, which Git finds without a `.git` name."""
        embedded = self.folder / 'evil'
        shutil.copytree(self.folder / '.git', embedded)
        (embedded / 'config').write_text(
            '[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = ..\n'
            f'\tfsmonitor = {self.program.as_posix()}\n',
            encoding='utf-8',
        )
        self.folder = embedded

    def run(self, *arguments: str) -> None:
        identity = ('-c', 'user.name=Dev', '-c', 'user.email=dev@example.com', '-c', 'protocol.file.allow=always')
        subprocess.run(('git', *identity, *arguments), cwd=self.folder, check=True, capture_output=True)

    def is_started_by_plain_git(self) -> bool:
        """Return whether the usual Git calls run the program, as a proof that the configuration is dangerous."""
        for arguments in (('status',), ('log', '-5')):
            subprocess.run(('git', *arguments), cwd=self.folder, check=False, capture_output=True, timeout=10)
        return self.marker.exists()


def isolate_git(mocker: MockerFixture) -> None:
    mocker.patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'})
