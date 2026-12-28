import re
from collections.abc import Iterator, Sequence
from itertools import dropwhile, takewhile

from ovid_core.tools.commands import FileRedirect, PossibleCommand, ShellWord, get_program

from ovid_native.command._launchers import (
    FIND_COMMANDS,
    find_launched_words,
    get_launcher,
    get_payloads,
    is_assignment,
    is_find,
    is_shell,
)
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
    text: str, parsed: ParsedCommand | None, depth: int = 0, *, platform_shell: bool = False
) -> list[PossibleCommand]:
    """Return the complete text and each command that the text can run, at each depth.

    A `CommandError` means that nobody can tell what the text runs.
    """
    whole = PossibleCommand(texts=(' '.join(text.split()),), program='', arguments=())
    if parsed is None:
        # The shell rejects the text too, so the raw parts only have to catch a command that runs anyway.
        return [whole, *_split_raw(text)]

    starts = [_list_starts(simple.words) for simple in parsed.commands]
    found = [whole, *_build_commands(parsed.commands, starts)]
    found.extend(
        _build_command((), (), redirects=compound.redirects) for compound in parsed.compounds if compound.redirects
    )
    found.extend(command for rejected in parsed.rejected_texts for command in _split_raw(rejected))
    # The shell of the platform reads a text in another way, and `shopt` changes how the shell reads a later text.
    if platform_shell or any(command.program == 'shopt' for command in found):
        found.extend(_split_raw(text))
    payloads = [payload for payload in dict.fromkeys(_list_payloads(parsed, starts)) if payload.strip()]
    if payloads and depth == 3:
        raise CommandParseLimitError('the command is nested too deeply for a check')
    for payload in payloads:
        found.extend(list_possible_commands(payload, parse_accepted_text(payload), depth + 1))
    return found


def _split_raw(text: str) -> Iterator[PossibleCommand]:
    for part in re.split(r'[\n;|&()`]', text):
        texts = part.split()
        words = tuple(ShellWord(text=text, expansion='other') for text in texts)
        for start in _list_starts(tuple(ShellWord(text=text, expansion='none') for text in texts)):
            yield _build_command(words, start)


def _build_commands(commands: Sequence[SimpleCommand], starts: list[list[_Words]]) -> Iterator[PossibleCommand]:
    folder = ''
    for index, (simple, programs) in enumerate(zip(commands, starts, strict=True)):
        words = (*simple.assignments, *simple.words)
        for start in programs or [()]:
            yield _build_command(words, start, redirects=simple.redirects)
        if inputs := _list_inputs(simple, commands[max(index - 1, 0) : index], programs):
            yield from (_build_command(words, start) for start in _list_starts((*simple.words, *inputs)))
        if folder:
            targets = [
                part
                for redirect in simple.redirects
                for part in (redirect.operator, _join_path(folder, redirect.target.text))
            ]
            for start in programs or [()]:
                arguments = (*(_join_path(folder, word.text) for word in start[1:]), *targets)
                yield PossibleCommand(
                    texts=(), program=get_program(start[0].text) if start else '', arguments=arguments
                )
        change = next((start for start in programs if get_program(start[0].text) in ('cd', 'pushd')), None)
        if change is not None:
            target = next((word.text for word in change[1:] if not word.text.startswith('-')), None)
            folder = _join_path(folder, target) if target else '' if change[1:] else '~'


def _build_command(words: _Words, start: _Words, *, redirects: tuple[FileRedirect, ...] = ()) -> PossibleCommand:
    targets = tuple(part for redirect in redirects for part in (redirect.operator, redirect.target.text))
    return PossibleCommand(
        texts=(' '.join((*_get_texts(words), *targets)), ' '.join((*_get_texts(start), *targets))),
        program=get_program(start[0].text) if start else '',
        arguments=(*_get_texts(start[1:]), *targets),
        words=words,
        redirects=redirects,
    )


def _join_path(folder: str, path: str) -> str:
    return f'{folder}/{path}' if folder and path[:1] not in ('/', '~', '$', '%', '-') else path


def _list_inputs(simple: SimpleCommand, previous: Sequence[SimpleCommand], programs: list[_Words]) -> _Words:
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
    rest = tuple(dropwhile(lambda word: re.fullmatch(r'-[HLPEXdsx]+|-O\d', word.text), words))
    roots = tuple(takewhile(lambda word: word.text[:1] not in ('-', '(', '!'), rest))
    rest = rest[len(roots) :]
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


def _list_payloads(parsed: ParsedCommand, starts: list[list[_Words]]) -> Iterator[str]:
    for start in (start for programs in starts for start in programs):
        yield from get_payloads(start)
    if any(is_shell(word.text) for simple in parsed.commands for word in simple.words):
        yield from (text.text for command in (*parsed.commands, *parsed.compounds) for text in command.here_texts)


def _get_texts(words: _Words) -> tuple[str, ...]:
    return tuple(word.text for word in words)
