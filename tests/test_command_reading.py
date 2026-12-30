import pytest
from ovid_core.tools.commands import CommandReading, PossibleCommand

from ovid_native.command.reading import read_command


# Each launcher gets the command after its options.
LAUNCHERS = (
    'sudo',
    'sudo -u root',
    'sudo --user=root',
    'sudo --user root',
    'sudo --us root',
    'sudo -uroot',
    'sudo -nu root',
    'sudo -R /x',
    'sudo --',
    'sudo -s',
    'sudo --unknown value',
    'sudo -ny value',
    'sudo A=1',
    'doas',
    'doas -u root',
    'doas -nu root',
    'env',
    'env -i',
    'env -',
    'env A=1',
    'env -u X',
    'env --unset X',
    'env --chdir /tmp',
    'env -P /bin',
    'env -S',
    "env -S '-i A=1'",
    'nice',
    'nice -n 5',
    'nice -5',
    'nice --adjustment 5',
    'timeout 5',
    'timeout -k 1 5',
    'timeout -s KILL 5',
    'timeout --signal=KILL 5',
    'timeout --signal KILL 5',
    'timeout --kill-after 1 5',
    'gtimeout 5',
    'nohup',
    'time',
    'time -p',
    '/usr/bin/time -v',
    '/usr/bin/time --format x',
    'command',
    'command -p',
    'builtin command',
    'exec',
    'exec -a x',
    'exec -ca x',
    'setsid',
    'setsid -f',
    'ionice',
    'ionice -c 3',
    'stdbuf -o0',
    'stdbuf -o 0',
    'chrt 10',
    'taskset 0x1',
    'taskset -c 0,1',
    'caffeinate',
    'caffeinate -t 5',
    'arch -arm64',
    'unshare',
    'unshare -r --mount',
    'nsenter -t 1 -m',
    'chroot /',
    'flock F',
    'strace',
    'strace -f -o log',
    'watch',
    'watch -n 1',
    'script -q /dev/null',
    'systemd-run',
    'systemd-run --user --unit x',
    'runuser -u root',
    'runuser -u root --',
    'pkexec',
    'xargs',
    'xargs -I{}',
    'xargs -0 -n 1',
    'echo / | xargs',
    'parallel',
    'busybox',
    'toybox',
    '~/bin/sudo',
    '$NONE sudo',
)
# Each launcher gets the command as one text.
TEXT_LAUNCHERS = (
    'env -S',
    'env -iS',
    'env --split-string',
    'eval',
    'bash -c',
    'sh -c',
    'bash -ec',
    'bash -O extglob -c',
    'bash +e -c',
    'bash -euo pipefail -c',
    'bash -co pipefail',
    'bash -c --',
    'bash -c -e',
    'ksh -c',
    'fish -c',
    'fish --command',
    'ash -c',
    'rbash -c',
    'bash <<<',
    'ksh <<<',
    'flock F -c',
    'su -c',
    'su root -c',
    'su - root -c',
    'su --command',
    'runuser -l root -c',
    'watch',
    'script -c',
    'busybox sh -c',
    'xargs sh -c',
    'sudo --unknown value bash -c',
    'trap',
    'cmd /c',
    'pwsh -Command',
    'compgen -C',
)


def list_possible(reading: CommandReading) -> list[PossibleCommand]:
    assert reading.possible is not None
    return list(reading.possible)


@pytest.mark.parametrize(
    'command',
    (
        *(f'{launcher} rm -r /' for launcher in LAUNCHERS),
        *(f"{launcher} 'rm -r /'" for launcher in TEXT_LAUNCHERS),
        "env --split-string='rm -r /'",
        "env -S'rm -r /'",
        "su --command='rm -r /' root",
        "su -c'rm -r /'",
        "alias x='rm -r /'",
        "printf -v 'a[$(rm -r /)]' x",
        "bash -c 'setsid rm -r /'",
        "parallel 'rm -r {}' ::: / /",
        "parallel --unknown 'rm -r /' ::: 1",
        'find . -exec rm -r / ;',
        r'find . -name x -exec echo {} + -exec sudo rm -r / \;',
        'find . -exec rm -r /',
        "shopt -u extglob; eval '!(rm -r /)'",
        'if x; then rm -r /; fi',
        'echo $(rm -r /)',
        "echo 'open; rm -r /",
        '/bin/RM.exe -r /',
    ),
)
def test_the_command_that_another_program_runs_is_possible(command: str) -> None:
    found = [item for item in list_possible(read_command(command)) if item.program == 'rm']

    assert '/' in [argument for item in found for argument in item.arguments]


@pytest.mark.parametrize(
    ('command', 'program', 'arguments'),
    (
        # `find` works on its folders when no test limits the found files.
        ('find / -delete', 'rm', ('-R', '/')),
        ('gfind -L /usr /tmp -delete', 'rm', ('-R', '/usr', '/tmp')),
        ("find / -mindepth 1 ! -name x -name '*' -delete", 'rm', ('-R', '/')),
        (r'find / ~ -type f -exec rm {} \;', 'rm', ('~', '-R')),
        ('xargs rm <<< /', 'rm', ('/',)),
        ('echo a / | xargs -n 1 rm', 'rm', ('a', '/')),
        # A later command works in the folder of an earlier `cd`.
        ('cd / && rm *', 'rm', ('//*',)),
        ('cd && rm x', 'rm', ('~/x',)),
        ('cd /tmp; pushd ../usr; sudo rm ./*', 'rm', ('/tmp/../usr/./*',)),
        ('cd /tmp; rm -r /etc', 'rm', ('-r', '/etc')),
        ('cd /dev && cat x > sda', 'cat', ('/dev/x', '>', '/dev/sda')),
        ('cd /dev; > sda', '', ('>', '/dev/sda')),
        ('{ x; } > /dev/sda', '', ('>', '/dev/sda')),
        ('A=1 x 2> log', 'x', ('>', 'log')),
        ('cd C:/ && x C:/a b', 'x', ('C:/a', 'C://b')),
        ("cd / && bash -c 'x a'", 'x', ('//a',)),
    ),
)
def test_possible_commands_have_the_arguments_that_the_text_implies(
    command: str, program: str, arguments: tuple[str, ...]
) -> None:
    assert (program, arguments) in [(item.program, item.arguments) for item in list_possible(read_command(command))]


@pytest.mark.parametrize(
    'command',
    (
        "find / -name '*.log' -delete",
        'cd - && rm *',
        'command -v rm',
        'xargs echo < list',
        'ls / | xargs rm -r',
        'sudo -l',
        'timeout',
        'sudo',
        'env -S',
        'env -iS; ls',
    ),
)
def test_a_limit_of_a_command_is_not_ignored(command: str) -> None:
    found = [item.arguments for item in list_possible(read_command(command)) if item.program == 'rm']

    assert not [arguments for arguments in found if '/' in arguments]


def test_a_possible_command_shows_its_words_its_redirects_and_its_texts() -> None:
    whole, written, launched = list_possible(read_command('A=1  sudo  git push "$X" > "a b"'))

    assert (whole.texts, whole.program, whole.words) == (('A=1 sudo git push "$X" > "a b"',), '', ())
    assert (written.program, launched.program) == ('sudo', 'git')
    assert launched.texts == ('A=1 sudo git push $X > a b', 'git push $X > a b')
    assert [(word.text, word.is_known) for word in launched.words] == [
        ('A=1', True),
        ('sudo', True),
        ('git', True),
        ('push', True),
        ('$X', False),
    ]
    assert [(redirect.operator, redirect.target.text) for redirect in launched.redirects] == [('>', 'a b')]


@pytest.mark.parametrize(
    ('command', 'reason'),
    (
        ('bash -c \'bash -c "bash -c \\"bash -c ls\\""\'', 'nested too deeply'),
        ('eval eval eval eval ls', 'nested too deeply'),
        (f'sudo --unknown {"x " * 600}', 'too many programs'),
        (f'{"( " * 100}ls{" )" * 100}', 'command'),
    ),
)
def test_a_text_that_the_reader_cannot_follow_has_no_possible_commands_and_a_reason(command: str, reason: str) -> None:
    reading = read_command(command)

    assert (reading.possible, reading.certain) == (None, ())
    assert reason in str(reading.incomplete_reason)


@pytest.mark.parametrize(
    ('command', 'texts'),
    (
        ('git status && ls -A | wc', ['git status', 'ls -A', 'wc']),
        ("rm 'a b' \\*", ["rm 'a b' '*'"]),
        ('ls *.py "$X"', [None]),
        ('bash run.sh', ['bash run.sh']),
        ('find . -name x', ['find . -name x']),
        ('pwsh run.ps1', ['pwsh run.ps1']),
        ('! git status; time ls', ['git status', 'ls']),
        ('git status; export A=1', ['git status', 'export A=1']),
    ),
)
def test_a_text_that_shows_each_program_gives_certain_commands(command: str, texts: list[str | None]) -> None:
    assert [item.exact_text for item in read_command(command).certain] == texts


@pytest.mark.parametrize(
    'command',
    (
        '',
        ' ; ',
        'A=1 git status',
        'git status > x',
        'cat <<< x',
        'sudo git status',
        '(git status)',
        '"git status" x',
        '$X status',
        'echo ${X@P}',
        'export PATH=x; git status',
        'bash',
        'bash -s',
        'bash /dev/stdin',
        'bash -c ls',
        'bash $X',
        '. $X',
        'pwsh -File $X',
        'find . $X',
        'find . -delete',
        'eval ls',
        "git status 'open",
    ),
)
def test_a_text_that_can_hide_a_program_gives_no_certain_command(command: str) -> None:
    assert read_command(command).certain == ()


def test_unknown_words_of_a_certain_command_match_only_a_wildcard() -> None:
    [command] = read_command('/usr/bin/Git log "$X" --oneline').certain

    assert command.program == 'git'
    assert command.text == '/usr/bin/Git log \0 --oneline'
    assert command.known_parts == ['/usr/bin/Git log', ' --oneline']


@pytest.mark.parametrize(
    ('command', 'certain'), (('git status --short', True), (r"git status $'\''; rm x; git status $'\''", False))
)
def test_the_shell_of_the_platform_makes_only_a_plain_text_certain(command: str, certain: bool) -> None:
    reading = read_command(command, platform_shell=True)

    assert bool(reading.certain) == certain
    assert ('rm' in [item.program for item in list_possible(reading)]) == (not certain)
