"""The values of the variables in a command text, as far as the text or its environment shows them."""

import re
from collections.abc import Mapping, Sequence

from ovid_core.tools.commands import ShellWord

from ovid_native.command._launchers import is_assignment
from ovid_native.command.models import SimpleCommand


# Each value that a variable can have. A value can contain another variable that has no known value.
type Variables = Mapping[str, tuple[str, ...]]

# The blocklist and the search for paths know these names of the home folder, so the words keep them.
HOME_NAMES = ('HOME', 'USERPROFILE')
_REFERENCE = re.compile(r'\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)(:?[?-][^{}]*)?\})')


def add_variables(commands: Sequence[SimpleCommand], outer: Variables) -> Variables:
    """Return `outer` with each value that a variable can get at some place of the text."""
    found: dict[str, dict[str, None]] = {}
    for word in (
        word for command in commands for word in (*command.assignments, *command.words) if is_assignment(word)
    ):
        name, _, value = word.text.partition('=')
        if name not in HOME_NAMES:
            # The reader cannot follow an array, so the variable stays unknown.
            text = f'${name}' if word.expansion == 'other' else value
            found.setdefault(name, dict.fromkeys(outer.get(name, ())))[text] = None

    variables = {**outer, **{name: tuple(values) for name, values in found.items()}}
    # A value can use a variable that uses another one. A longer chain stays unknown.
    for name in (*found, *found, *found):
        values = dict.fromkeys(text for value in variables[name] for text in _expand_text(value, variables, skip=name))
        # A variable of a long loop stays unknown, because each value makes the check slower.
        variables[name] = tuple(values) if len(values) <= 16 else (f'${name}',)
    return variables


def expand_commands(commands: tuple[SimpleCommand, ...], variables: Variables) -> list[tuple[SimpleCommand, ...]]:
    """Return the commands of the text once for each value of the variables that they use."""
    names = {name for command in commands for word in _list_words(command) for name in _list_names(word.text)}
    max_values = 1 if len(commands) > 500 else 16
    used = {name: variables[name] for name in names if 0 < len(variables.get(name, ())) <= max_values}
    if not used:
        return [commands]

    found: dict[tuple[SimpleCommand, ...], None] = {}
    for values in _list_combinations(used):
        # The reader does not know whether quotes keep the spaces of a value in one word, so it returns both readings.
        for has_fields in (False, True):
            found[tuple(_expand_command(command, values, has_fields=has_fields) for command in commands)] = None
    return list(found)


def _expand_command(command: SimpleCommand, values: Variables, *, has_fields: bool) -> SimpleCommand:
    expanded = command.model_copy(
        update={
            'words': tuple(
                part for word in command.words for part in _expand_word(word, values, has_fields=has_fields)
            ),
            'redirects': tuple(
                redirect.model_copy(update={'target': target})
                for redirect in command.redirects
                for target in _expand_word(redirect.target, values, has_fields=False)
            ),
            'here_texts': tuple(
                part for word in command.here_texts for part in _expand_word(word, values, has_fields=False)
            ),
        }
    )
    return command if expanded == command else expanded


def _expand_word(word: ShellWord, values: Variables, *, has_fields: bool) -> tuple[ShellWord, ...]:
    if word.expansion != 'value':
        return (word,)
    [text] = _expand_text(word.text, values)
    if text == word.text:
        return (word,)
    is_open = '$' in text or '`' in text
    expansion = 'value' if is_open else 'pattern' if re.search(r'[*?\[{~]', text) else 'none'
    return tuple(ShellWord(text=part, expansion=expansion) for part in (text.split() if has_fields else (text,)))


def _expand_text(text: str, variables: Variables, *, skip: str | None = None) -> tuple[str, ...]:
    names = _list_names(text)
    used = {name: variables[name] for name in names if name in variables and name != skip}
    longest = max((len(value) for values in used.values() for value in values), default=0)
    # Values that contain each other can become very long. No system opens such a path.
    if not used or len(names) * longest > 4_096:
        return (text,)
    return tuple(
        _REFERENCE.sub(lambda match, values=values: _get_value(match, values), text)
        for values in _list_combinations(used)
    )


def _get_value(match: re.Match[str], values: Variables) -> str:
    [value] = values.get(match[1] or match[2], (match[0],))
    # An empty variable gives the other text of `${name:-text}`.
    return value if value or match[3] is None else match[0]


def _list_combinations(variables: Variables) -> list[Variables]:
    """Return maps with one value for each name, so that each value is in one of them."""
    count = max(map(len, variables.values()))
    return [
        {name: (values[min(index, len(values) - 1)],) for name, values in variables.items()} for index in range(count)
    ]


def _list_names(text: str) -> list[str]:
    return [match[1] or match[2] for match in _REFERENCE.finditer(text)]


def _list_words(command: SimpleCommand) -> tuple[ShellWord, ...]:
    words = (*command.words, *(redirect.target for redirect in command.redirects), *command.here_texts)
    return tuple(word for word in words if word.expansion == 'value')
