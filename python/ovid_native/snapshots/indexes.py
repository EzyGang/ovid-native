import ctypes
import os
import shutil
import sys
from contextlib import suppress
from pathlib import Path


def prepare_index_folder(folder: Path) -> None:
    """Create the folder for the Git index of this process, with a former index of the same workspace in it.

    The name of `folder` is `<workspace key>.<process ID>`. A former index keeps the first `add` incremental. The
    process takes over the folder of an ended process, removes the other ones, and copies the index of a running one.
    """
    key = folder.stem
    found = [path for path in folder.parent.glob(f'{key}.*') if path.suffix[1:].isdigit() and path != folder]
    # Version 0.3.1 has one index file for all processes, and a process of that version can still run.
    indexes = sorted((*(path / 'index' for path in found), folder.parent / key), key=_get_time, reverse=True)
    for index in indexes:
        if index.parent == folder.parent or is_process_alive(int(index.parent.suffix[1:])):
            continue
        if folder.exists():
            shutil.rmtree(index.parent, ignore_errors=True)
            continue
        # Another process can take over the same folder at this moment.
        with suppress(OSError):
            index.parent.rename(folder)

    if not folder.exists():
        folder.mkdir(mode=0o700)
        for index in indexes:
            with suppress(OSError):
                # Git compares the time of the index with the times of the files, so the copy keeps the time.
                shutil.copy2(index, folder / 'index')
                break
    (folder / 'index.lock').unlink(missing_ok=True)


def is_process_alive(pid: int) -> bool:
    """Tell whether a process with `pid` runs. On Windows `os.kill` ends the process, so the check asks the kernel."""
    if sys.platform == 'win32':
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: the process runs under another user
        try:
            exit_code = ctypes.c_ulong()
            # 259 is STILL_ACTIVE. When the query fails, the process counts as alive.
            return not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)) or exit_code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

    return True


def _get_time(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0
