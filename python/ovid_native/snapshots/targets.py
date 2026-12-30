import os
import stat
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from ovid_native.snapshots.errors import SnapshotError


NESTED_REPOSITORY = '160000'


class RestoreTargets(NamedTuple):
    removed: tuple[str, ...]
    written: tuple[str, ...]
    skipped: tuple[str, ...]


def find_restore_targets(
    root: Path, paths: Sequence[str], *, stored: Mapping[str, str], present: Mapping[str, str], unknown: Collection[str]
) -> RestoreTargets:
    """Tell what a restore does with each path, and raise `SnapshotError` when a folder does not permit it.

    `stored` and `present` map the paths of the snapshot and of the workspace now to their Git modes. The restore skips
    each path whose state in the snapshot is `unknown`, and each file whose content the store does not hold now,
    because no later restore can bring that content back.
    """
    # A snapshot holds no file behind a symbolic link, so such a target is a file outside the snapshot.
    files = {path for path in paths if _is_file(root / path) and (root / path).parent.resolve() == (root / path).parent}
    held = {path.casefold() for path in present}
    skipped = {path for path in files if path.casefold() not in held}
    skipped |= {path for path in paths if is_covered(path, unknown) or _is_in_repository(path, stored, present)}
    removed = files - skipped - stored.keys()
    skipped |= {path for path in paths if path in stored and _is_blocked(root, path, removed)}
    written = tuple(path for path in paths if path in stored and path not in skipped)

    _require_writable_folders(root, (*removed, *written))

    return RestoreTargets(tuple(sorted(removed)), written, tuple(sorted(skipped)))


def is_covered(path: str, locations: Collection[str]) -> bool:
    """Tell whether `locations` has the path or a folder above it."""
    return any(location in locations for location in _get_locations(path))


def is_unreadable(path: Path) -> bool:
    """Tell whether Git cannot add a file because of the file itself, for example a device or a file without access."""
    try:
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            with path.open('rb') as file:
                file.read(1)
    except FileNotFoundError, NotADirectoryError:
        return False
    except OSError:
        return True

    return not (stat.S_ISREG(mode) or stat.S_ISLNK(mode) or stat.S_ISDIR(mode))


def _require_writable_folders(root: Path, paths: Sequence[str]) -> None:
    for path in paths:
        folder = next(parent for parent in (root / path).parents if parent.is_dir() and not parent.is_symlink())
        if not os.access(folder, os.W_OK | os.X_OK):
            raise SnapshotError(f'The restore changed no file, because this folder is not writable: {folder}')


def _get_locations(path: str) -> tuple[str, ...]:
    return (path, *(str(folder) for folder in PurePosixPath(path).parents[:-1]))


def _is_file(path: Path) -> bool:
    return path.is_symlink() or (path.exists() and not path.is_dir())


def _is_in_repository(path: str, *modes: Mapping[str, str]) -> bool:
    return any(entries.get(folder) == NESTED_REPOSITORY for entries in modes for folder in _get_locations(path))


def _is_blocked(root: Path, path: str, removed: Collection[str]) -> bool:
    """Tell whether Git would remove another file or link to write this one."""
    folders = (location for location in _get_locations(path)[1:] if _is_file(root / location))
    if any(folder not in removed for folder in folders):
        return True

    target = root / path
    if target.is_symlink():
        return False
    entries = (Path(folder, name) for folder, names, files in os.walk(target) for name in (*names, *files))
    return any(_is_file(entry) and entry.relative_to(root).as_posix() not in removed for entry in entries)
