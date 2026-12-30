import re
from collections.abc import Sequence
from functools import cache
from itertools import dropwhile, takewhile

from ovid_core.tools.commands import ShellWord, get_program

from ovid_native.command._windows import WINDOWS_SHELLS, get_windows_payloads


# The options of each program that runs the command in its arguments. `ab` are options without a value, `a:` takes a
# value, `a::` takes a value only in the same word, `a!` runs no command, and the value of `a*` holds the first words
# of the command. `+1` is the number of operands before the command. An option that is not here makes the command
# unknown, so a deny check then looks at each later word.
_LAUNCHERS = {
    'arch': 'c h d: e: -32 -64 -arm64 -arm64e -i386 -x86_64 -x86_64h -arch:',
    'builtin': '',
    'busybox': '',
    'caffeinate': 'dimsu t: w:',
    'chroot': '+1 n u: g: G: --groups: --userspec: --skip-chdir',
    'chrt': '+1 abdfimoprRv T: P: D: --all-tasks --batch --fifo --idle --other --pid --rr --verbose',
    'command': 'p v! V!',
    'doas': 'Lns C: a: u:',
    'env': 'i0v u: C: P: S* --chdir: --debug --ignore-environment --null --split-string* --unset:',
    'exec': 'cl a:',
    'flock': '+1 Fenosux E: c: w: --close --command: --conflict-exit-code: --exclusive --nonblock --shared --timeout: '
    '--unlock --verbose',
    'ionice': 't c: n: p: P: u: --class: --classdata: --ignore --pid:',
    'nice': '0123456789 n: --adjustment:',
    'nohup': '',
    'nsenter': 'aFZ C:: i:: m:: n:: p:: r:: T:: u:: U:: w:: G: S: t: --all --cgroup --ipc --mount --net --no-fork '
    '--pid --root --setgid: --setuid: --target: --time --user --uts --wd',
    'parallel': '0Xkmqruv a: C: I: L: N: P: S: d: j: l:: n: --bar --colsep: --delay: --dry-run --eta --halt: --jobs: '
    '--joblog: --keep-order --progress --results: --retries: --tag --timeout: --verbose --will-cite',
    'pkexec': '--disable-internal-agent --keep-cwd --user:',
    'runuser': 'fmPpl G: c: g: s: u: w: --command: --group: --login --pty --shell: --user:',
    'script': '+1 adefkpqr B: E: I: O: T: c: m: o: t:: --append --command: --flush --quiet --return --timing',
    'setsid': 'cfw --ctty --fork --wait',
    'stdbuf': 'e: i: o: --error: --input: --output:',
    'strace': 'cCdDfFhikqrtTvVwxyYzZ a: b: e: E: I: o: O: p: P: s: S: u: U: X: --follow-forks --output: --trace:',
    'su': '+1 flmPp G: c: g: s: w: --command: --group: --login --pty --shell:',
    'sudo': 'ABbEeHiKklNnPSsVv C: D: R: T: U: a: c: g: h: p: r: t: u: --askpass --background --chdir: --chroot: '
    '--edit --group: --host: --list --login --non-interactive --preserve-env --prompt: --reset-timestamp --set-home '
    '--shell --stdin --user: --validate',
    'systemd-run': 'GPSdqrt E: H: M: p: u: --collect --description: --gid: --no-block --on-active: --on-calendar: '
    '--pipe --property: --pty --quiet --same-dir --scope --setenv: --slice: --system --uid: --unit: --user --wait '
    '--working-directory:',
    'taskset': '+1 acp --all-tasks --cpu-list --pid',
    'time': 'ahlpqvV f: o: --append --format: --output: --portability --quiet --verbose',
    'timeout': '+1 fpv k: s: --foreground --kill-after: --preserve-status --signal: --verbose',
    'toybox': '',
    'unshare': 'CTUcfimnpru G: R: S: w: --cgroup --fork --ipc --map-current-user --map-root-user --mount --mount-proc '
    '--net --pid --root: --setgid: --setuid: --user --uts --wd:',
    'watch': 'Cbcegprtwx d:: n: q: s: --color --differences --errexit --exec --interval: --no-title --precise',
    'wsl': 'e h! l! t! v! d: u: --cd: --distribution: --distribution-id: --exec --export! --help! --import! '
    '--install! --list! --manage! --mount! --set-default! --set-version! --shell-type: --shutdown! --status! --system '
    '--terminate! --unmount! --unregister! --update! --user: --version!',
    'xargs': '0Xoprtx E: I: J: L: P: R: S: a: d: e:: i:: l:: n: s: --arg-file: --delimiter: --interactive --max-args: '
    '--max-lines --max-procs: --no-run-if-empty --null --replace --verbose',
}
FIND_COMMANDS = ('-exec', '-execdir', '-ok', '-okdir')


def is_shell(word: str) -> bool:
    return re.fullmatch(r'(a|ba|c|da|fi|k|mk|rba|tc|z)?sh', get_program(word)) is not None


def is_find(program: str) -> bool:
    return program in ('find', 'gfind')


def is_assignment(word: ShellWord) -> bool:
    name, equals, _ = word.text.partition('=')
    return bool(equals) and name.isidentifier()


def get_launcher(program: str) -> str | None:
    # Homebrew installs the GNU programs with the prefix `g`.
    return _LAUNCHERS.get(program, _LAUNCHERS.get(program.removeprefix('g')))


def runs_other_program(words: tuple[ShellWord, ...]) -> bool:
    """Return true when the first word is not the program that does the work of the command."""
    program = get_program(words[0].text)
    if is_find(program):
        return any(word.text in (*FIND_COMMANDS, '-delete') for word in words)
    return is_assignment(words[0]) or get_launcher(program) is not None


def can_run_unknown_text(words: tuple[ShellWord, ...]) -> bool:
    """Return true when an expansion can become an option that makes the program run a text."""
    program = get_program(words[0].text)
    if program in WINDOWS_SHELLS:
        return not all(word.is_known for word in words)
    if is_find(program):
        return any(word.expansion == 'value' for word in words)
    # These programs read no such option after their first operand.
    has_option_first = is_shell(program) or program in ('.', 'source', 'printf')
    return has_option_first and not all(word.is_known for word in words[1:2])


def get_payloads(words: tuple[ShellWord, ...]) -> tuple[str, ...]:
    """Return the texts in the arguments that the program runs as commands."""
    program, arguments = get_program(words[0].text), tuple(word.text for word in words[1:])
    if program == 'eval':
        return (' '.join(arguments),)
    if program == 'trap':
        return arguments[:1]
    if program == 'alias':
        return tuple(value for name, equals, value in (word.partition('=') for word in arguments) if equals)
    if program == 'compgen':
        return tuple(word.removeprefix('-C') for word in arguments)
    if program == 'printf' and any(word.startswith('-v') for word in arguments):
        # The shell runs the substitutions in the index of the variable after `-v`.
        return arguments[:2]
    if program in ('watch', 'parallel', 'gparallel', 'wsl'):
        command = find_launched_words(words, _LAUNCHERS[program.removeprefix('g')])
        return arguments if command is None else (' '.join(word.text for word in command),)
    if is_shell(program) or program in ('su', 'runuser', 'flock', 'script'):
        return _get_command_option(arguments)
    return get_windows_payloads(program, arguments) if program in WINDOWS_SHELLS else ()


def split_find_words(words: Sequence[ShellWord]) -> tuple[tuple[ShellWord, ...], tuple[ShellWord, ...]]:
    """Return the search folders of `find`, and its tests and commands."""
    rest = tuple(dropwhile(lambda word: re.fullmatch(r'-[HLPEXdsx]+|-O\d', word.text), words))
    roots = tuple(takewhile(lambda word: word.text[:1] not in ('-', '(', '!'), rest))
    return roots, rest[len(roots) :]


def find_launched_words(words: tuple[ShellWord, ...], launcher: str) -> tuple[ShellWord, ...] | None:
    """Return the words after the options and operands of a launcher, or `None` when it has an unknown option."""
    options, operands = _parse_launcher(launcher)
    words = words[1:]
    while words and words[0].text.startswith('-'):
        option, words = words[0], words[1:]
        if option.text == '--':
            break
        found = _match_option(option.text, options)
        if found is None:
            return None
        kind, value = found
        if kind == '!':
            return ()
        if kind == '*':
            if value is None and not words:
                return ()
            # `env -S` splits the text itself, without a shell.
            source, words = (words[0], words[1:]) if value is None else (option, words)
            text = re.sub(r'[\'"]', '', (source.text if value is None else value).replace(r'\_', ' '))
            words = (*(ShellWord(text=part, expansion=source.expansion) for part in text.split()), *words)
        elif kind == ':' and value is None:
            words = words[1:]
    return words[operands:]


def _get_command_option(arguments: tuple[str, ...]) -> tuple[str, ...]:
    """Return the text of an option such as `-c`, `-lc` or `--command=`, which can also stand after later options."""
    for index, word in enumerate(arguments):
        found = re.fullmatch(r'--(?:\w+-)?command(?:=(.*))?|-\w*?c(.*)', word, re.DOTALL)
        if found is None:
            continue
        while index < len(arguments) and arguments[index][:1] in ('-', '+'):
            option, index = arguments[index], index + 1
            if option == '--':
                break
            # `-o` and `-O` of a shell take a value.
            index += option[:2] != '--' and option[-1] in 'oO'
        return tuple(text for text in (found[1] or found[2], *arguments[index : index + 1]) if text)
    return ()


def _match_option(word: str, options: dict[str, str]) -> tuple[str, str | None] | None:
    """Return the kind of the option in the word, and its value when that is in the same word."""
    if word in options:
        return options[word], None
    if word.startswith('--'):
        name, equals, value = word.partition('=')
        # A program with long options also accepts the start of a name.
        kinds = {options[name]} if name in options else {options[key] for key in options if key.startswith(name)}
        return (kinds.pop(), value if equals else None) if len(kinds) == 1 else None
    for index, letter in enumerate(word[1:], start=2):
        kind = options.get(f'-{letter}')
        if kind is None:
            return None
        if kind:
            return kind, word[index:] or None
    return '', None


@cache
def _parse_launcher(launcher: str) -> tuple[dict[str, str], int]:
    options: dict[str, str] = {}
    operands = 0
    for token in launcher.split():
        name = token.rstrip(':*!')
        if name.startswith('+'):
            operands = int(name)
        elif name.startswith('-'):
            options[name] = token[len(name) :]
        else:
            options.update({f'-{letter}': token[len(name) :] for letter in name})
    return options, operands
