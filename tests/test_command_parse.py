import pytest

from ovid_native.command.errors import (
    CommandConfigurationError,
    CommandError,
    CommandParseLimitError,
    CommandSyntaxError,
)
from ovid_native.command.models import CompoundCommand, FileRedirect, ParsedCommand, ShellWord, SimpleCommand
from ovid_native.command.parse import parse_command


def _known(text: str) -> ShellWord:
    return ShellWord(text=text, expansion='none')


@pytest.mark.parametrize(('word', 'is_known'), (("'a b'", True), ('*.x', False), ('$x', False), ('${x@P}', False)))
def test_only_a_word_without_an_expansion_is_known(word: str, is_known: bool) -> None:
    [command] = parse_command(f'echo {word}').commands

    assert command.words[1].is_known == is_known


def test_parse_command_describes_what_the_text_runs() -> None:
    parsed = parse_command('{ A=1 git log "$x" 2>&1 >out <<<in; } &>>all; echo $(| x)')

    log = SimpleCommand(
        words=(_known('git'), _known('log'), ShellWord(text='$x', expansion='value')),
        assignments=(_known('A=1'),),
        redirects=(FileRedirect(operator='>', target=_known('out')),),
        here_texts=(_known('in'),),
    )
    echo = SimpleCommand(
        words=(_known('echo'), ShellWord(text='$(| x)', expansion='other')), assignments=(), redirects=(), here_texts=()
    )
    group = CompoundCommand(
        kind='group', redirects=(FileRedirect(operator='&>>', target=_known('all')),), here_texts=()
    )
    assert parsed == ParsedCommand(commands=(log, echo), compounds=(group,), rejected_texts=('| x',), shells=(0, 0))


def test_parse_command_names_the_subshells_the_pipes_and_the_values_of_a_loop() -> None:
    parsed = parse_command('for x in a $b; do c; done | (d)')

    assert [(command.words[0].text, command.shell, command.is_piped) for command in parsed.commands] == [
        ('c', 1, False),
        ('d', 3, True),
    ]
    assert parsed.shells == (0, 0, 0, 2)
    assert parsed.compounds[0].assignments == (_known('x=a'), ShellWord(text='x=$b', expansion='value'))


@pytest.mark.parametrize(
    ('command', 'error'),
    (
        ("echo 'open", CommandSyntaxError),
        ('( ' * 100, CommandParseLimitError),
        ('echo \x00', CommandConfigurationError),
    ),
)
def test_parse_command_maps_native_errors(command: str, error: type[CommandError]) -> None:
    with pytest.raises(error):
        parse_command(command)
