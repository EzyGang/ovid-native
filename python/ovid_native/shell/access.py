import asyncio
import os
import re
from collections.abc import Iterator
from pathlib import PurePath

from ovid_core.credentials.environment import SECRET_VARIABLES
from ovid_core.tools.access import CallAccess, CommandAccess
from ovid_core.tools.commands import CommandReading

from ovid_native.command.reading import read_command
from ovid_native.shell.models import ShellCommandArguments
from ovid_native.workspace.access import get_literal_root


# The common systems open no longer path, and the check of a longer text can take seconds.
_MAX_PATH_CHARS = 4_096


async def describe_shell_call(arguments: ShellCommandArguments, *, platform_shell: bool = False) -> CallAccess:
    """Read the command of a call, and list the paths that its words and redirects show.

    `platform_shell` is true for a job on a pseudoterminal, which does not run in the embedded shell.
    """
    # The parser and the search for paths can take long for a large text.
    return await asyncio.to_thread(_describe_call, arguments, platform_shell=platform_shell)


def _describe_call(arguments: ShellCommandArguments, *, platform_shell: bool) -> CallAccess:
    # Only a path matters for a check. Each other value stays unknown, because it can be a secret.
    paths = {name: value for name, value in os.environ.items() if PurePath(value).is_absolute()}
    known = {name: value for name, value in paths.items() if name not in SECRET_VARIABLES}
    reading = read_command(arguments.command, platform_shell=platform_shell, variables={**known, **arguments.env})
    if arguments.env:
        # A variable such as `PATH` can change what each program does.
        reading = reading.model_copy(update={'certain': ()})
    folder = arguments.cwd or '.'
    paths = dict.fromkeys(str(PurePath(folder, path)) for path in _list_paths(reading))
    command = CommandAccess(folder=folder, reading=reading, paths=tuple(paths))
    return CallAccess(complete=reading.possible is not None, commands=(command,))


def _list_paths(reading: CommandReading) -> Iterator[str]:
    commands = reading.possible or ()
    words = dict.fromkeys(
        (word.text, word.is_known)
        for item in commands
        for word in (*item.words, *(redirect.target for redirect in item.redirects))
    )
    # A command without words is one that `cd` implies. Its arguments start with the folder of the `cd`.
    words |= dict.fromkeys((argument, False) for item in commands if not item.words for argument in item.arguments)
    for text, is_known in words:
        # The second text is the value of a word such as `--file=secret/key`.
        for part in (text, text.partition('=')[2]):
            path = part if is_known else _find_expanded_folder(part)
            if path and len(path) <= _MAX_PATH_CHARS:
                yield os.path.expanduser(path)


def _find_expanded_folder(text: str) -> str:
    """Return the known start of a word with an expansion, because the shell adds the other part."""
    home = re.sub(r'^\$(HOME\b|\{HOME\})', '~', text.strip('\'"'))
    return get_literal_root(home, '*?[{$`')
