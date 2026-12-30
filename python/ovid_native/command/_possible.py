import re
from collections.abc import Iterator, Sequence
from itertools import dropwhile

from ovid_core.tools.commands import FileRedirect, PossibleCommand, ShellWord, get_program

from ovid_native.command._folders import Starts, get_known_folder, join_path, track_folders
from ovid_native.command._launchers import (
    FIND_COMMANDS,
    find_launched_words,
    get_launcher,
    get_payloads,
    is_assignment,
    is_find,
    is_shell,
    split_find_words,
)
from ovid_native.command._variables import Variables, add_variables, expand_commands
from ovid_native.command._windows import WINDOWS_SHELLS
from ovid_native.command.errors import CommandConfigurationError, CommandParseLimitError, CommandSyntaxError
from ovid_native.command.models import ParsedCommand, SimpleCommand
from ovid_native.command.parse import parse_command


type _Words = tuple[ShellWord, ...]


def parse_accepted_text(text: str) -> ParsedCommand | None:
    """Return `None` for a text that the shell rejects."""
    try:
        return parse_command(text)
    except CommandSyntaxError, CommandConfigurationError:
        return None


def list_possible_commands(
    text: str,
    parsed: ParsedCommand | None,
    variables: Variables,
    *,
    depth: int = 0,
    folder: str = '',
    platform_shell: bool = False,
) -> list[PossibleCommand]:
    """Return the complete text and each command that the text can run, at each depth.

    `variables` holds the values that the text gets from outside, and `folder` is the folder where it starts.
    A `CommandError` means that nobody can tell what the text runs.
    """
    whole = _build_text(text, folder)
    if parsed is None:
        # The shell rejects the text too, so the raw parts only have to catch a command that runs anyway.
        return [whole, *_split_raw(text)]

    written = (*_list_compounds(parsed), *parsed.commands)
    variables = add_variables(written, variables)
    found, payloads = [whole], dict[tuple[str, str], None]()
    for commands in expand_commands(written, variables):
        starts = [_list_starts(simple.words) for simple in commands]
        folders = track_folders(commands, parsed.shells, starts, folder)
        found.extend(_build_commands(written, commands, starts, folders))
        payloads |= dict.fromkeys(_list_payloads(commands, starts, folders))
    found.extend(command for rejected in parsed.rejected_texts for command in _split_raw(rejected))
    # The shell of the platform reads a text in another way, and `shopt` changes how the shell reads a later text.
    if platform_shell or any(command.program == 'shopt' for command in found):
        found.extend(_split_raw(text))
    if payloads and depth == 3:
        raise CommandParseLimitError('the command is nested too deeply for a check')
    for payload, start in payloads:
        inner = parse_accepted_text(payload)
        found.extend(list_possible_commands(payload, inner, variables, depth=depth + 1, folder=start))
    return list(dict.fromkeys(found))


def _list_compounds(parsed: ParsedCommand) -> Iterator[SimpleCommand]:
    """Return each loop and group that opens a file or sets a variable, as a command without a program."""
    for item in parsed.compounds:
        if item.assignments or item.redirects or item.here_texts:
            yield SimpleCommand(
                words=(), assignments=item.assignments, redirects=item.redirects, here_texts=item.here_texts
            )


def _build_text(text: str, folder: str) -> PossibleCommand:
    return PossibleCommand(texts=(' '.join(text.split()),), program='', arguments=(), folder=get_known_folder(folder))


def _split_raw(text: str) -> Iterator[PossibleCommand]:
    # A `{` as a word of its own starts a block of PowerShell.
    for part in re.split(r'[\n;|&()`]|(?<!\S)[{}](?!\S)', text):
        texts = part.split()
        words = tuple(ShellWord(text=text, expansion='other') for text in texts)
        for start in _list_starts(tuple(ShellWord(text=text, expansion='none') for text in texts)):
            yield _build_command(words, start)


def _build_commands(
    written: Sequence[SimpleCommand], commands: Sequence[SimpleCommand], starts: Starts, folders: list[str]
) -> Iterator[PossibleCommand]:
    """Return the entries of each command. `commands` holds the `written` commands with the values of variables."""
    for index, (simple, programs, folder) in enumerate(zip(commands, starts, folders, strict=True)):
        if simple is not written[index]:
            yield _build_text(' '.join(_get_texts(written[index].words)), folder)
        words = (*simple.assignments, *simple.words)
        has_input = simple.is_piped or bool(simple.here_texts)
        for start in programs or [()]:
            yield _build_command(words, start, redirects=simple.redirects, folder=folder, has_input=has_input)
        if inputs := _list_inputs(simple, commands[max(index - 1, 0) : index], programs):
            for start in _list_starts((*simple.words, *inputs)):
                yield _build_command((*words, *inputs), start, folder=folder, has_input=has_input)
        if folder:
            targets = _list_targets(simple.redirects, folder)
            for start in programs or [()]:
                arguments = (*(join_path(folder, word.text) for word in start[1:]), *targets)
                yield PossibleCommand(
                    texts=(), program=get_program(start[0].text) if start else '', arguments=arguments
                )


def _list_targets(redirects: Sequence[FileRedirect], folder: str = '') -> tuple[str, ...]:
    return tuple(
        part for redirect in redirects for part in (redirect.operator, join_path(folder, redirect.target.text))
    )


def _build_command(
    words: _Words,
    start: _Words,
    *,
    redirects: tuple[FileRedirect, ...] = (),
    folder: str | None = None,
    has_input: bool = False,
) -> PossibleCommand:
    targets = _list_targets(redirects)
    return PossibleCommand(
        texts=(' '.join((*_get_texts(words), *targets)), ' '.join((*_get_texts(start), *targets))),
        program=get_program(start[0].text) if start else '',
        arguments=(*_get_texts(start[1:]), *targets),
        words=words,
        redirects=redirects,
        folder=None if folder is None else get_known_folder(folder),
        has_input=has_input,
    )


def _list_inputs(simple: SimpleCommand, previous: Sequence[SimpleCommand], programs: Sequence[_Words]) -> _Words:
    """Return the arguments that `xargs` reads from a here-text or from an `echo` before it."""
    if not any(get_program(start[0].text) in ('xargs', 'gxargs', 'parallel', 'gparallel') for start in programs):
        return ()
    words = [*simple.here_texts]
    for command in previous:
        if command.words and get_program(command.words[0].text) in ('echo', 'printf'):
            words.extend(command.words[1:])
    return tuple(ShellWord(text=text, expansion=word.expansion) for word in words for text in word.text.split())


def _list_starts(words: _Words) -> list[_Words]:
    """Return the words from each program on that the command can run, for the checks that deny or ask.

    A launcher with an unknown option can run each later word, and an unknown word can expand to nothing.
    """
    pending, starts = [words], list[_Words]()
    while pending:
        start = tuple(dropwhile(is_assignment, pending.pop()))
        if not start:
            continue
        starts.append(start)
        if len(starts) > 500:
            raise CommandParseLimitError('the command can start too many programs for a check')
        if not start[0].is_known:
            pending.append(tuple(dropwhile(lambda word: not word.is_known, start)))
        pending.extend(_list_launched(start))
    return starts


def _list_launched(words: _Words) -> Iterator[_Words]:
    program = get_program(words[0].text)
    if is_find(program):
        yield from _list_find_commands(words[1:])
    launcher = get_launcher(program)
    if launcher is None:
        return

    command = find_launched_words(words, launcher)
    if command is not None:
        yield command
        return
    # The first words are enough to reach the limit of `_list_starts`.
    for index, word in enumerate(words[1:1_000], start=1):
        if not word.text.startswith('-'):
            yield words[index:]


def _list_find_commands(words: _Words) -> Iterator[_Words]:
    """Return the commands of `find`, and what they do to the search folders when no test limits the found files."""
    roots, rest = split_find_words(words)
    commands, tests, index = list[_Words](), list[str](), 0
    while index < len(rest):
        test, index = rest[index].text, index + 1
        if test not in FIND_COMMANDS:
            tests.append(test)
            continue
        start = index
        while index < len(rest) and rest[index].text != ';' and _get_texts(rest[index - 1 : index + 1]) != ('{}', '+'):
            index += 1
        commands.append(rest[start:index])
        index += 1
    yield from commands

    if _has_limiting_test(tests):
        return
    # `find` visits each file in the folder, so its command works like a recursive one.
    recursive = ShellWord(text='-R', expansion='none')
    if '-delete' in tests:
        yield (ShellWord(text='rm', expansion='none'), recursive, *roots)
    for command in commands:
        for root in roots if any('{}' in word.text for word in command) else ():
            found = (word.model_copy(update={'text': word.text.replace('{}', root.text)}) for word in command)
            yield (*found, recursive)


def _has_limiting_test(tests: list[str]) -> bool:
    neutral = 'a|and|d|delete|depth|follow|ls|maxdepth|mindepth|mount|not|o|or|print|print0|prune|quit|type|x|xdev'
    return any(
        re.fullmatch(rf'-({neutral})|[^-].*', test) is None and previous not in ('!', '-not') and value != '*'
        for previous, test, value in zip(['', *tests], tests, [*tests[1:], ''], strict=False)
    )


def _list_payloads(commands: Sequence[SimpleCommand], starts: Starts, folders: list[str]) -> Iterator[tuple[str, str]]:
    """Return each text that a program in the commands runs, and the folder where it starts."""
    texts = [
        (text, folder)
        for programs, folder in zip(starts, folders, strict=True)
        for start in programs
        for text in get_payloads(start)
    ]
    words = [word.text for simple in commands for word in simple.words]
    if any(is_shell(text) or get_program(text) in WINDOWS_SHELLS for text in words):
        inputs = zip(commands, folders, strict=True)
        texts += [(text.text, folder) for command, folder in inputs for text in command.here_texts]
    yield from ((text, folder) for text, folder in texts if text.strip())


def _get_texts(words: _Words) -> tuple[str, ...]:
    return tuple(word.text for word in words)
