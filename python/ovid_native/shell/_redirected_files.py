from pathlib import Path
from stat import S_ISREG

from ovid_native.command.models import WorkspaceCommandRequest
from ovid_native.command.reading import read_command


type FileStamps = dict[Path, tuple[int, int, int] | None]


def read_target_stamps(request: WorkspaceCommandRequest, root: Path) -> FileStamps:
    """Return the state of each file that a redirect in the command names, for a comparison after the command."""
    if '>' not in request.command:
        return {}

    targets = {
        redirect.target.text
        for item in read_command(request.command).possible or ()
        for redirect in item.redirects
        if '>' in redirect.operator and redirect.target.is_known
    }
    return {path: _read_stamp(path) for path in (root / (request.cwd or '') / target for target in sorted(targets))}


def list_changed_files(before: FileStamps, root: Path) -> list[str]:
    """Return the files that the redirects changed. The text of a command does not show its other changes."""
    changed = [path.resolve() for path, stamp in before.items() if _read_stamp(path) not in (None, stamp)]
    return [(path.relative_to(root) if path.is_relative_to(root) else path).as_posix() for path in changed]


def _read_stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        status = path.stat()
    except OSError:
        return None
    return (status.st_ino, status.st_mtime_ns, status.st_size) if S_ISREG(status.st_mode) else None
