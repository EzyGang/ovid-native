"""The folder in which each command of a text runs."""

import re
from collections.abc import Sequence

from ovid_core.tools.commands import ShellWord, get_program

from ovid_native.command.models import SimpleCommand


# The commands that each simple command can start, from their program on.
type Starts = Sequence[Sequence[tuple[ShellWord, ...]]]


def track_folders(commands: Sequence[SimpleCommand], shells: Sequence[int], starts: Starts, start: str) -> list[str]:
    """Return the folder of each command, with an expansion when only the run knows it. No text is the first folder."""
    folders = {0: start}
    found: list[str] = []
    for command, programs in zip(commands, starts, strict=True):
        shell = command.shell
        while shell not in folders:
            shell = shells[shell]
        folder = folders[shell]
        found.append(folder)
        for words in programs:
            if get_program(words[0].text) in ('cd', 'popd', 'pushd'):
                folder = _change_folder(folder, words)
        # A subshell starts in the folder of its parent, and its own changes end with it.
        folders[command.shell] = folder
    return found


def get_known_folder(folder: str) -> str | None:
    """Return the folder of `track_folders` for a check, or `None` when only the run knows it."""
    return None if re.search(r'[$`*?\[{]', folder) else folder or '.'


def join_path(folder: str, path: str) -> str:
    is_relative = path[:1] not in ('/', '~', '$', '%', '-') and re.match(r'[A-Za-z]:', path) is None
    return f'{folder}/{path}' if folder and is_relative else path


def _change_folder(folder: str, words: tuple[ShellWord, ...]) -> str:
    program, arguments = get_program(words[0].text), [word.text for word in words[1:]]
    target = next((text for text in arguments if not text.startswith(('-', '+'))), None)
    # The systems open no longer path, and the check of many long folders takes seconds.
    if target is not None and program != 'popd' and len(changed := join_path(folder, target)) <= 1_024:
        return changed
    return '~' if program == 'cd' and target is None and '-' not in arguments else '$OLDPWD'
