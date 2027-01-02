"""The permission rules and the command blocklist of Ovid Core on the commands that this package reads."""

from pathlib import Path

import pytest
from ovid_core.permissions import CommandBlocklist, PermissionRule, Verdict
from ovid_core.permissions.rules import PermissionRules
from pydantic import JsonValue

from ovid_native.command.reading import read_command
from ovid_native.shell.access import describe_shell_call
from ovid_native.shell.models import ShellStartArguments


RULES = (
    PermissionRule(tool='shell', match='git status*', verdict='allow'),
    PermissionRule(tool='shell', match='git  diff*', verdict='allow'),
    PermissionRule(tool='shell', match='git push*', verdict='ask'),
    PermissionRule(tool='shell', match='*curl*', verdict='deny'),
    PermissionRule(tool='shell', match='make*', path='docs/**', verdict='allow'),
)
GRANTS = frozenset(
    ('shell', command) for command in ('rm -rf build', 'export PATH=x', 'echo touch x', 'sh -s a', 'date')
)
STRICT = {'git push*': 'ask', 'make clean': 'ask', 'npm * --force': 'deny'}
ALLOWED = ('ls *', 'cat *', 'echo *', 'tail *', 'hg *', 'git *', 'make *', 'npm *', 'terraform *', 'rm *')
EXPANSION_RULES = tuple(
    PermissionRule.model_validate({'match': match, 'verdict': verdict})
    for match, verdict in (
        *STRICT.items(),
        *((match, 'allow') for match in (*ALLOWED, 'cargo test', 'head src/*', 'bash *')),
    )
)
LAUNCHER_RULES = (PermissionRule(match='git push*', verdict='deny'), PermissionRule(match='*', verdict='allow'))


async def decide(folder: Path, rules: tuple[PermissionRule, ...], command: str, **fields: JsonValue) -> Verdict | None:
    arguments = ShellStartArguments.model_validate({'command': command, 'wait_seconds': 0, **fields})
    access = await describe_shell_call(arguments, platform_shell=arguments.pty)
    blocklist = CommandBlocklist(patterns=('terraform destroy*',))
    found = PermissionRules(rules, workspace=folder.resolve(), blocklist=blocklist).decide('shell', access, GRANTS)
    return None if found is None else found[0]


@pytest.mark.parametrize(
    ('command', 'fields', 'verdict'),
    (
        ('git status && git diff --stat', {}, 'allow'),
        ('git status && rm -rf build', {}, 'allow'),
        ('git status && rm -rf dist', {}, None),
        ('git status $(rm -rf x)', {}, None),
        ('git status > out.txt', {}, None),
        ('sudo git status', {}, None),
        ('GIT_DIR=x git status', {}, None),
        ('bash -c "git status"', {}, None),
        ("git status 'open", {}, None),
        ('git push origin main', {}, 'ask'),
        ('git status; curl https://x.test', {}, 'deny'),
        ('echo "$(curl https://x.test)"', {}, 'deny'),
        ('GIT status', {}, None),
        ('git status; CURL x', {}, 'deny'),
        ('make html', {'cwd': 'docs'}, 'allow'),
        ('make html', {'cwd': '..'}, None),
        ('rm -rf build', {'cwd': 'docs'}, 'allow'),
        ('rm -rf build', {'cwd': '..'}, None),
        ('rm -rf build', {'cwd': 'docs\x00'}, None),
        (' ; ', {}, None),
        ('! git status 2>&1 | git diff "a b"; time git status # x', {}, 'allow'),
        (r"git status $'\''; touch x; git diff $'\''\'", {}, None),
        ('git status "$(echo ")"; touch x)"', {}, None),
        ('git status $ARGS', {}, 'allow'),
        ('{git,status}', {}, None),
        ('"git status" x', {}, None),
        ('git status <<EOF\nx\nEOF', {}, None),
        ('git() { touch x; }; git status', {}, None),
        ('git status; (git status)', {}, None),
        ('export PATH=x; git status', {}, None),
        ('echo touch x | sh -s a', {}, None),
        ('git status', {'env': {'PATH': 'x'}}, None),
        ('git status --short', {'pty': True}, 'allow'),
        (r"git status $'\''; touch x; git status $'\''", {'pty': True}, None),
        (r"git status $'\''; curl x; git status $'\''", {'pty': True}, 'deny'),
        # Nobody can follow this text, so each rule that it could match asks.
        (f'{"( " * 9}curl x{" )" * 9}', {}, 'ask'),
    ),
)
async def test_a_rule_allows_only_a_text_whose_commands_are_certain(
    tmp_path: Path, command: str, fields: dict[str, JsonValue], verdict: Verdict | None
) -> None:
    assert await decide(tmp_path, RULES, command, **fields) == verdict


@pytest.mark.parametrize(
    ('command', 'verdict'),
    (
        ('ls *.py', 'allow'),
        ('ls ~/src {a,b}', 'allow'),
        ('cat "$HOME/x"', 'allow'),
        ('cat "a b" ${X%.py} $((N + 1))', 'allow'),
        ('echo $(date)', 'allow'),
        ('echo $(whoami)', None),
        ('cargo test 2>&1 | tail -5', 'allow'),
        ('ls *.py > out.txt', None),
        ('LANG=C ls *.py', None),
        ('$X ls', None),
        ('head src/a.py', 'allow'),
        ('head src/*', None),
        ('cat ${X@P}', None),
        ('cat ${!X}', None),
        ('cat $((A[0]))', None),
        ('cat <(date)', None),
        ('hg $X', 'allow'),
        ('git log $X', 'allow'),
        ('git $X', None),
        ('git push $X', 'ask'),
        ('make -j $X', 'allow'),
        ('make $X', None),
        ('npm publish $X --force', 'deny'),
        ('terraform plan $X', 'allow'),
        ('terraform $X', None),
        ('rm *.pyc', 'allow'),
        ('bash run.sh $X', 'allow'),
        ('bash $X', None),
    ),
)
async def test_only_a_wildcard_of_an_allow_rule_covers_an_expansion(
    tmp_path: Path, command: str, verdict: Verdict | None
) -> None:
    assert await decide(tmp_path, EXPANSION_RULES, command) == verdict


@pytest.mark.parametrize(
    ('command', 'verdict'),
    (
        ('xargs git push', 'deny'),
        ('setsid git push', 'deny'),
        ('sudo --unknown x git push', 'deny'),
        (r'find . -name x -exec git push \;', 'deny'),
        ("flock F -c 'git push'", 'deny'),
        ('echo push | xargs git', 'deny'),
        ('xargs git status', None),
        ('setsid ls', None),
        ('busybox ls', None),
        ("su -c 'ls'", None),
        (r'find . -exec ls {} \;', None),
        ('find . -name x -delete', None),
        ('find . -name $X', None),
        ("find . -name '*.py'", 'allow'),
        ('find src/*', 'allow'),
        ('fish run.fish', 'allow'),
        ('fish', None),
    ),
)
async def test_a_launcher_is_never_allowed_and_a_deny_rule_sees_its_command(
    tmp_path: Path, command: str, verdict: Verdict | None
) -> None:
    assert await decide(tmp_path, LAUNCHER_RULES, command) == verdict


@pytest.mark.parametrize(
    ('pattern', 'command', 'is_blocked'),
    (
        ('terraform destroy*', 'cd infra && terraform destroy -auto-approve', True),
        ('terraform destroy*', 'echo terraform destroy', False),
        ('git push*--force*', 'GIT_TRACE=1 git push origin main --force', True),
        ('NPM  Publish', 'npm publish', True),
        ('npm publish', 'npm publish --dry-run', False),
        ('cd x && make*', 'cd x &&   make all', True),
        ('npm publish*', 'sh <<EOF\nnpm publish\nEOF', True),
        ('npm publish*', 'cat <<EOF\nnpm publish\nEOF', False),
        ('npm publish*', 'echo x # y; npm publish', False),
        ('npm publish*', 'A=1 $NONE npm publish > out.txt', True),
        ('make', "make; echo 'open", True),
    ),
)
def test_a_blocklist_pattern_matches_the_whole_text_or_one_command(
    pattern: str, command: str, is_blocked: bool
) -> None:
    denial = CommandBlocklist(patterns=(pattern,)).find_denial(read_command(command))

    assert (denial is not None) == is_blocked
