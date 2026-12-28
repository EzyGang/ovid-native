import asyncio
import os
from pathlib import PurePath

import pytest
from ovid_core.tools.access import CommandAccess
from pydantic import JsonValue

from ovid_native.shell.access import describe_shell_call
from ovid_native.shell.models import ShellStartArguments


HOME = os.path.expanduser('~')


def describe(command: str, **fields: JsonValue) -> tuple[bool, CommandAccess]:
    arguments = ShellStartArguments.model_validate({'command': command, 'wait_seconds': 0, **fields})
    access = asyncio.run(describe_shell_call(arguments, platform_shell=arguments.pty))
    [found] = access.commands
    assert (access.paths, access.resources) == ((), ())
    return access.complete, found


@pytest.mark.parametrize(
    ('command', 'fields', 'certain', 'complete'),
    (
        ('git push', {}, ['git push'], True),
        ('git push', {'env': {'PATH': '/tmp'}}, [], True),
        ('git push $(date)', {'pty': True}, [], True),
        ('git push', {'pty': True}, ['git push'], True),
        ('eval eval eval eval git push', {}, [], False),
    ),
)
def test_a_command_that_can_run_another_program_is_not_certain(
    command: str, fields: dict[str, JsonValue], certain: list[str], complete: bool
) -> None:
    is_complete, access = describe(command, **fields)

    assert [item.exact_text for item in access.reading.certain] == certain
    assert (is_complete, access.folder) == (complete, '.')


@pytest.mark.parametrize(
    ('command', 'path'),
    (
        ('cat secret/key', 'secret/key'),
        ('tool --file=secret/key', 'secret/key'),
        ('tool --file=~/secret', f'{HOME}/secret'),
        ('echo x > secret/out', 'secret/out'),
        ('cat secret/*.txt', 'secret'),
        ('cat *.txt', '.'),
        ('cat secret/$NAME/key', 'secret'),
        ('cat ~/secret/*', f'{HOME}/secret'),
        ('cat "$HOME/secret/key"', f'{HOME}/secret/key'),
        ('cat ${HOME}/secret/key', f'{HOME}/secret/key'),
        ('cd secret && cat key', 'secret/key'),
        ('cd docs; echo x > secret/out', 'docs/secret/out'),
        ("bash -c 'cat secret/key'", 'secret/key'),
    ),
)
def test_the_access_lists_each_path_that_a_word_shows(command: str, path: str) -> None:
    _, access = describe(command)
    _, below = describe(command, cwd='sub')

    assert str(PurePath(path)) in access.paths
    assert below.folder == 'sub'
    assert str(PurePath('sub', path)) in below.paths


def test_the_access_has_no_path_that_no_system_can_open() -> None:
    _, access = describe(f'cat {"x" * 5000} short')

    assert 'short' in access.paths
    assert max(map(len, access.paths)) < 100
