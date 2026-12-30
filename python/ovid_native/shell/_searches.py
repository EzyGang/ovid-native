"""The folders that a command reads with everything in them."""

from collections.abc import Iterator
from pathlib import PurePath

from ovid_core.tools.commands import PossibleCommand, ShellWord

from ovid_native.command._launchers import is_find, split_find_words


_ALIASES = {
    'bsdtar': 'tar',
    'egrep': 'grep',
    'fdfind': 'fd',
    'fgrep': 'grep',
    'gcp': 'cp',
    'ggrep': 'grep',
    'gls': 'ls',
    'gtar': 'tar',
}
# The options that make each program read a complete folder. A program without options here always does it.
_RECURSIVE = {
    'ack': (),
    'ag': (),
    'cp': ('R', 'a', 'r', '--archive', '--recursive'),
    'fd': (),
    'grep': ('R', 'r', '--dereference-recursive', '--recursive'),
    'ls': ('R', '--recursive'),
    'rg': (),
    'rsync': ('a', 'r', '--archive', '--recursive'),
    'scp': ('r',),
    'tar': ('c', 'r', 'u', '--append', '--create', '--update'),
    'tree': (),
    'zip': ('R', 'r', '--recurse-paths'),
}
# The options that take the next word as their value.
_VALUES = {
    'ack': 'ABCm',
    'ag': 'ABCGm',
    'cp': 'St',
    'fd': 'ESXcdejtx',
    'grep': 'ABCDdefm',
    'ls': 'ITw',
    'rg': 'ABCEMTdefgjmrt',
    'rsync': 'Tef',
    'scp': 'FJPSciloX',
    'tar': 'CTXbf',
    'tree': 'ILPo',
    'zip': 'bint',
}
_LONG_VALUES = (
    '--directory',
    '--exclude',
    '--exclude-dir',
    '--extension',
    '--file',
    '--glob',
    '--iglob',
    '--include',
    '--max-count',
    '--max-depth',
    '--regexp',
    '--target-directory',
    '--type',
)


def list_search_roots(command: PossibleCommand) -> tuple[str, ...]:
    """Return each folder, as the command names it, whose files and folders at each depth the command reads."""
    arguments = command.arguments[: len(command.arguments) - 2 * len(command.redirects)]
    if is_find(command.program):
        return _list_find_roots(arguments)
    program = _ALIASES.get(command.program, command.program)
    if program not in _RECURSIVE:
        return ()

    # The options of `tar` can stand without a dash.
    is_bundle = program == 'tar' and arguments[:1] and not arguments[0].startswith('-')
    pairs = list(_read_arguments((f'-{arguments[0]}', *arguments[1:]) if is_bundle else arguments, _VALUES[program]))
    recursive = _RECURSIVE[program]
    if recursive and ('d', 'recurse') not in pairs and not any(name in recursive for name, _ in pairs):
        return ()
    return _list_tar_roots(pairs) if program == 'tar' else _list_roots(program, pairs, has_input=command.has_input)


def _list_roots(program: str, pairs: list[tuple[str, str]], *, has_input: bool) -> tuple[str, ...]:
    options = {name for name, _ in pairs}
    operands = [value for name, value in pairs if not name]
    if program in ('cp', 'rsync', 'scp'):
        has_target_option = not options.isdisjoint(('t', '--target-directory')) and program == 'cp'
        return tuple(operands if has_target_option else operands[:-1])
    has_pattern_option = program in ('grep', 'rg') and not options.isdisjoint(
        ('e', 'f', '--file', '--files', '--regexp')
    )
    roots = operands if program in ('ls', 'tree') or has_pattern_option else operands[1:]
    # Without a folder, these programs search the text that they get as their input.
    reads_input = has_input and program in ('ack', 'ag', 'rg')
    return tuple(roots) or (() if reads_input or program == 'zip' else ('.',))


def _list_find_roots(arguments: tuple[str, ...]) -> tuple[str, ...]:
    roots, tests = split_find_words(tuple(ShellWord(text=text, expansion='none') for text in arguments))
    texts = [word.text for word in tests]
    # With this limit, `find` shows only the names in the folder itself.
    is_flat = any(pair in (('-maxdepth', '0'), ('-maxdepth', '1')) for pair in zip(texts, texts[1:], strict=False))
    return () if is_flat else tuple(word.text for word in roots) or ('.',)


def _list_tar_roots(pairs: list[tuple[str, str]]) -> tuple[str, ...]:
    folder, roots = PurePath(), list[str]()
    for name, value in pairs:
        if name in ('C', '--directory'):
            folder /= value
        elif not name:
            roots.append(str(folder / value))
    return tuple(roots)


def _read_arguments(arguments: tuple[str, ...], values: str) -> Iterator[tuple[str, str]]:
    """Return each option with its value, and each operand with an empty name."""
    index = 0
    while index < len(arguments):
        word, index = arguments[index], index + 1
        if word == '--':
            yield from (('', operand) for operand in arguments[index:])
            return
        if word.startswith('--'):
            name, equals, value = word.partition('=')
            if not equals and name in _LONG_VALUES:
                value, index = ''.join(arguments[index : index + 1]), index + 1
            yield name, value
            continue
        if not word.startswith('-') or word == '-':
            yield '', word
            continue
        for position, letter in enumerate(word[1:], start=2):
            if letter not in values:
                yield letter, ''
                continue
            value = word[position:]
            if not value:
                value, index = ''.join(arguments[index : index + 1]), index + 1
            yield letter, value
            break
