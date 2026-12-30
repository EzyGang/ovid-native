import asyncio
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from ovid_native.files.models import (
    ApplyPatchEditRequest,
    HashlineEditRequest,
    WorkspaceFileReadRequest,
    WorkspaceMoveRequest,
    WorkspaceWriteRequest,
)
from ovid_native.workspace.errors import WorkspaceError
from ovid_native.workspace.service import NativeWorkspaceSession


pytestmark = pytest.mark.skipif(sys.platform != 'darwin', reason='Only macOS mounts a disk image without a privilege')


@pytest.fixture(scope='module')
def disk(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A disk without hard links and without a rename that keeps an existing file."""
    folder = tmp_path_factory.mktemp('exfat')
    image, mount = folder / 'disk.dmg', folder / 'mount'
    create = ('hdiutil', 'create', '-quiet', '-size', '8m', '-fs', 'ExFAT', '-volname', 'OVID', str(image))
    subprocess.run(create, check=True)
    attach = ('hdiutil', 'attach', '-quiet', '-nobrowse', '-mountpoint', str(mount), str(image))
    subprocess.run(attach, check=True)
    try:
        yield mount
    finally:
        subprocess.run(('hdiutil', 'detach', '-quiet', '-force', str(mount)), check=True)


def _read_disk(root: Path) -> dict[str, str]:
    files = (path for path in root.rglob('*') if path.is_file() and not path.name.startswith('._'))
    return {path.relative_to(root).as_posix(): path.read_text() for path in files}


def test_new_and_moved_files_work_and_never_replace_a_file(disk: Path) -> None:
    root = disk / 'files'
    root.mkdir()

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=root)
        await workspace.files.write_file(WorkspaceWriteRequest(path='new/a.txt', content='one\n'))
        await workspace.files.write_file(WorkspaceWriteRequest(path='kept.txt', content='mine\n'))
        with pytest.raises(WorkspaceError):
            await workspace.files.move_file(WorkspaceMoveRequest(path='new/a.txt', destination='kept.txt'))
        await workspace.files.move_file(WorkspaceMoveRequest(path='new/a.txt', destination='b.txt'))
        patch = (
            '*** Begin Patch\n*** Add File: added.txt\n+new\n'
            '*** Update File: b.txt\n*** Move to: c.txt\n@@\n-one\n+two\n*** End Patch\n'
        )
        await workspace.files.apply_patch(ApplyPatchEditRequest(input=patch))
        await workspace.close()

    asyncio.run(run())

    assert _read_disk(root) == {'kept.txt': 'mine\n', 'added.txt': 'new', 'c.txt': 'two\n'}


def test_hashline_moves_and_deletes_files(disk: Path) -> None:
    root = disk / 'hashline'
    root.mkdir()
    for name, content in (('plain.txt', 'one\n'), ('edited.txt', 'one\n'), ('empty.txt', ''), ('old.txt', 'x\n')):
        (root / name).write_text(content)

    async def run() -> None:
        workspace = NativeWorkspaceSession(root=root, edit_mode='hashline')
        for name, change in (
            ('plain.txt', 'MV moved.txt'),
            ('edited.txt', 'PUT {line}.={line}:\n+two\nMV changed.txt'),
            ('empty.txt', 'REM'),
            ('old.txt', 'REM'),
        ):
            read = await workspace.files.read_file(WorkspaceFileReadRequest(path=name))
            assert read.observation is not None
            line = ''.join(f'{row.line_number}:{row.short_hash}' for row in read.lines)
            text = f'*** Begin Patch\n[{name}#{read.observation.tag}]\n{change.format(line=line)}\n*** End Patch\n'
            await workspace.files.apply_hashline(HashlineEditRequest(input=text))
        await workspace.close()

    asyncio.run(run())

    assert _read_disk(root) == {'moved.txt': 'one\n', 'changed.txt': 'two\n'}
    assert not [path for path in root.iterdir() if path.name.startswith('.ovid')]
