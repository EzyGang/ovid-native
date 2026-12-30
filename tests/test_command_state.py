"""The folders and the variables that the reader follows through a command text."""

import pytest

from ovid_native.command.reading import read_command


@pytest.mark.parametrize(
    ('command', 'folders'),
    (
        ('x; cd docs && x; cd ../lib; x', ['.', 'docs', 'docs/../lib']),
        ('cd && x; pushd ~/a; x', ['~', '~/a']),
        ('cd "$DIR" && x 1; cd sub; x 2; cd /tmp; x', [None, None, '/tmp']),
        ('cd docs; cd -; x; popd; x 2', [None, None]),
        ('pushd docs; pushd; x', [None]),
        ('cd -P docs && x', ['docs']),
        (f'cd {"a" * 2000} && x', [None]),
        ('cd docs | x; cd lib & x', ['.', '.']),
    ),
)
def test_each_command_has_the_folder_after_cd(command: str, folders: list[str | None]) -> None:
    reading = read_command(command)

    assert [item.folder for item in reading.certain if item.program == 'x'] == folders
    assert [item.folder for item in (reading.possible or ()) if item.program == 'x' and item.words] == folders


@pytest.mark.parametrize(
    ('command', 'folders'),
    (
        ('(cd docs; (cd api; x); x); x', ['docs/api', 'docs', '.']),
        ("cd docs && bash -c 'x; cd api; x'", ['docs', 'docs/api']),
        ('for d in a b; do cd $d; x; done', ['a', 'b']),
    ),
)
def test_a_subshell_and_a_nested_text_start_in_the_folder_around_them(command: str, folders: list[str]) -> None:
    reading = read_command(command)

    assert [item.folder for item in (reading.possible or ()) if item.program == 'x' and item.words] == folders


@pytest.mark.parametrize(
    'command',
    (
        'x=/; rm -r "$x"',
        'x=/; rm -r ${x:?}',
        'export x=/ && rm -r $x',
        "x='-r /'; rm $x",
        "x='rm -r /'; $x",
        'x=/; y=$x; rm -r $y',
        'for x in a /; do rm -r $x; done',
        "x=/ bash -c 'rm -r $x'",
        'x=/; echo $x | xargs rm -r',
    ),
)
def test_a_command_shows_the_values_that_its_text_gives_a_variable(command: str) -> None:
    found = [item.arguments for item in read_command(command).possible or () if item.program == 'rm']

    assert ('-r', '/') in found


@pytest.mark.parametrize(
    ('command', 'arguments'),
    (
        ('A=log; x > $A', ('>', 'log')),
        ('cd / && x $PWD', ('//.',)),
        # A value that nobody knows stays as the text has it.
        ('x $A', ('$A',)),
        ("A=1; x '$A'", ('$A',)),
        ('A=; x ${A:-b}', ('${A:-b}',)),
        ('A=(1 2); x $A', ('$A',)),
        ('A=$A:/b; x $A', ('$A:/b',)),
        ('A=$(b); x $A', ('$(b)',)),
        ('HOME=/a; x $HOME', ('$HOME',)),
        (f'for i in {" ".join(map(str, range(20)))}; do x $i; done', ('$i',)),
        (f'A={"a" * 3000}; x $A$A', ('$A$A',)),
    ),
)
def test_a_command_shows_each_word_with_the_known_values(command: str, arguments: tuple[str, ...]) -> None:
    assert arguments in [item.arguments for item in read_command(command).possible or () if item.program == 'x']


def test_a_group_shows_the_value_in_its_redirect() -> None:
    reading = read_command('A=log; { x; } > $A')

    assert ('>', 'log') in [item.arguments for item in reading.possible or ()]


def test_the_variables_of_the_call_fill_a_command_that_keeps_its_written_text() -> None:
    reading = read_command('rm "$DIR/x" $HOME $PWD', variables={'DIR': '/a b', 'HOME': '/root', 'PWD': '/server'})

    removals = [item for item in (reading.possible or ()) if item.program == 'rm']
    assert [item.arguments for item in removals] == [('/a b/x', '$HOME', '.'), ('/a', 'b/x', '$HOME', '.')]
    assert 'rm $DIR/x $HOME $PWD' in [text for item in (reading.possible or ()) for text in item.texts]
    assert [item.exact_text for item in reading.certain] == [None]


def test_a_text_with_many_commands_uses_only_variables_with_one_value() -> None:
    reading = read_command(f'a=1; for b in 1 2; do x $a $b; done{"; y" * 600}')

    assert [item.arguments for item in (reading.possible or ()) if item.program == 'x'] == [('1', '$b')]
