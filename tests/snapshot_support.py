import ctypes
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from ovid_core.runtime import ConversationId, RunId

from ovid_native.snapshots.models import RunSnapshot


def write_files(folder: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content)


def read_files(folder: Path) -> dict[str, str]:
    files = (path for path in folder.rglob('*') if path.is_file() and '.git' not in path.parts)

    return {path.relative_to(folder).as_posix(): path.read_text() for path in files}


@contextmanager
def prevent_reads(path: Path) -> Generator[None]:
    """Make a file unreadable. On Windows, an open handle that shares nothing does this, the same as a busy program."""
    if sys.platform == 'win32':
        kernel = ctypes.windll.kernel32
        kernel.CreateFileW.restype = ctypes.c_void_p
        handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
        assert handle != ctypes.c_void_p(-1).value
        try:
            yield
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))
        return

    path.chmod(0)
    try:
        yield
    finally:
        path.chmod(0o600)


def run_git(folder: Path, *arguments: str) -> str:
    identity = ('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid')
    command = ('git', *identity, *arguments)

    return subprocess.run(command, cwd=folder, check=True, capture_output=True, text=True).stdout


def list_snapshot(store: Path, snapshot_id: str) -> list[str]:
    return run_git(store / 'store.git', 'ls-tree', '-r', '--name-only', snapshot_id).splitlines()


def create_clone(folder: Path) -> None:
    write_files(folder, {'library.txt': 'one\n'})
    run_git(folder, 'init', '-q')
    run_git(folder, 'add', '-A')
    run_git(folder, 'commit', '-qm', 'first')


def build_run(before: str, after: str) -> tuple[RunSnapshot, RunSnapshot]:
    conversation_id, run_id = ConversationId.new(), RunId.new()

    return (
        RunSnapshot(conversation_id=conversation_id, run_id=run_id, stage='before', snapshot_id=before),
        RunSnapshot(conversation_id=conversation_id, run_id=run_id, stage='after', snapshot_id=after),
    )
