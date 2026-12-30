import re
from collections.abc import Mapping
from types import MappingProxyType

from ovid_core.tools.commands import CertainCommand, CommandReading

from ovid_native.command._folders import get_known_folder, track_folders
from ovid_native.command._launchers import can_run_unknown_text, get_payloads, is_shell, runs_other_program
from ovid_native.command._possible import list_possible_commands, parse_accepted_text
from ovid_native.command._variables import HOME_NAMES
from ovid_native.command.errors import CommandError
from ovid_native.command.models import ParsedCommand, SimpleCommand


def read_command(
    text: str, *, platform_shell: bool = False, variables: Mapping[str, str] = MappingProxyType({})
) -> CommandReading:
    """Return the commands that `text` can run and the commands that it runs for sure, without running it.

    `platform_shell` is true for a job on a pseudoterminal, which does not run in the embedded shell.
    `variables` holds the known values of environment variables. `CommandReading.possible` shows a command with these
    values and with the values that the text itself gives a variable.
    The function raises no error for a text that it cannot read. Then `CommandReading.possible` is `None`.
    The call blocks its thread, so an async caller runs it in a worker thread.
    """
    # The shell sets `PWD` to the folder of the command, and the folder of this process has another value.
    values = {**{name: (value,) for name, value in variables.items() if name not in HOME_NAMES}, 'PWD': ('.',)}
    try:
        parsed = parse_accepted_text(text)
        possible = list_possible_commands(text, parsed, values, platform_shell=platform_shell)
    except CommandError as error:
        return CommandReading(incomplete_reason=str(error))

    # All shells read a text without special characters alike.
    is_shared_syntax = re.fullmatch(r'[\w@+=:,./ -]+', text, re.ASCII) is not None
    certain = _list_certain_commands(parsed) if parsed and (is_shared_syntax or not platform_shell) else ()
    return CommandReading(possible=tuple(possible), certain=certain)


def _list_certain_commands(parsed: ParsedCommand) -> tuple[CertainCommand, ...]:
    if parsed.compounds or not all(map(_is_certain, parsed.commands)):
        return ()
    folders = track_folders(parsed.commands, parsed.shells, [(simple.words,) for simple in parsed.commands], '')
    commands = tuple(
        CertainCommand(words=simple.words, folder=get_known_folder(folder))
        for simple, folder in zip(parsed.commands, folders, strict=True)
    )
    return () if any(map(_is_state_change, commands[:-1])) else commands


def _is_certain(simple: SimpleCommand) -> bool:
    words = simple.words
    if not words or not words[0].is_known or any(word.expansion == 'other' for word in words):
        return False
    if simple.assignments or simple.redirects or simple.here_texts:
        return False

    # A program name with a space reads like a program and its argument.
    texts = tuple(word.text for word in words)
    is_plain_program = texts[0].split() == [texts[0]] and not runs_other_program(words)
    # A shell without a script file runs the commands in its standard input. An option can hide that no file follows.
    script = texts[1] if len(texts) > 1 else ''
    reads_input = (is_shell(texts[0]) or texts[0] in ('.', 'source')) and (
        not script or script.startswith(('-', '+', '/dev/', '/proc/'))
    )
    return is_plain_program and not reads_input and not can_run_unknown_text(words) and not get_payloads(words)


def _is_state_change(command: CertainCommand) -> bool:
    """Return true for a builtin that can change which program a later command in the same text runs."""
    return command.words[0].text in (
        '.',
        'alias',
        'declare',
        'enable',
        'export',
        'hash',
        'local',
        'read',
        'readonly',
        'set',
        'shopt',
        'source',
        'typeset',
        'unset',
    )
