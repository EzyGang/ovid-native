import asyncio
import os
import re
from collections.abc import Iterator
from pathlib import PurePath

from ovid_core.credentials.environment import SECRET_VARIABLES
from ovid_core.tools.access import CallAccess, CommandAccess
from ovid_core.tools.commands import CommandReading

from ovid_native.command.reading import read_command
from ovid_native.shell._searches import list_search_roots
from ovid_native.shell.models import ShellCommandArguments
from ovid_native.workspace.access import get_literal_root


# The common systems open no longer path, and the check of a longer text can take seconds.
_MAX_PATH_CHARS = 4_096
_HOME = re.compile(r'\$(?:env:)?(?:HOME|USERPROFILE)\b|\$\{(?:HOME|USERPROFILE)\}|%USERPROFILE%', re.IGNORECASE)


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
    command = CommandAccess(
        folder=folder,
        reading=reading,
        paths=tuple(dict.fromkeys(str(PurePath(folder, path)) for path in _list_paths(reading))),
        searched=tuple(dict.fromkeys(str(PurePath(folder, path)) for path in _list_searched(reading))),
    )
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
        # A word can hold a path after a sign, such as `--file=a`, `@a`, `HEAD:a` or `type=bind,source=a`.
        parts = (text, *(text.partition(sign)[2] for sign in '=@:'), *re.split('[=@:,;]', text))
        for part in dict.fromkeys(parts):
            path = _find_path(part, is_known=is_known)
            if path and len(path) <= _MAX_PATH_CHARS:
                yield path


def _list_searched(reading: CommandReading) -> Iterator[str]:
    for item in reading.possible or ():
        # The entry with words has the same arguments as the one that `cd` implies.
        roots = list_search_roots(item) if item.words else ()
        known = {word.text for word in item.words if word.is_known}
        for root in roots:
            path = _find_path(root, is_known=root in known)
            yield str(PurePath(os.path.expanduser(item.folder or '.'), path))


def _find_path(text: str, *, is_known: bool) -> str:
    """Return the path in a text, or the known start of it, because the shell adds the other part of an expansion."""
    if home := _HOME.match(text.strip('\'"')):
        text = f'~{text.strip("'\"")[home.end() :]}'.replace('\\', '/')
    return os.path.expanduser(text if is_known else get_literal_root(text.strip('\'"'), '*?[{$`'))
