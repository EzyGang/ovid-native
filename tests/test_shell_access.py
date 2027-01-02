import os
from pathlib import PurePath

import pytest
from ovid_core.tools.access import CommandAccess
from pydantic import JsonValue
from pytest_mock import MockerFixture

from ovid_native.shell.access import describe_shell_call
from ovid_native.shell.models import ShellStartArguments


HOME = os.path.expanduser('~')


async def describe(command: str, **fields: JsonValue) -> tuple[bool, CommandAccess]:
    arguments = ShellStartArguments.model_validate({'command': command, 'wait_seconds': 0, **fields})
    access = await describe_shell_call(arguments, platform_shell=arguments.pty)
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
async def test_a_command_that_can_run_another_program_is_not_certain(
    command: str, fields: dict[str, JsonValue], certain: list[str], complete: bool
) -> None:
    is_complete, access = await describe(command, **fields)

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
        ('curl -d @secret/key x', 'secret/key'),
        ('curl -F file=@secret/key x', 'secret/key'),
        ('git show HEAD:secret/key', 'secret/key'),
        ('docker run -v ./secret:/data x', 'secret'),
        ('docker run --mount type=bind,source=secret,target=/data x', 'secret'),
        ('cat $USERPROFILE/.ssh/id', f'{HOME}/.ssh/id'),
        ('cat "${USERPROFILE}/.ssh/$X"', f'{HOME}/.ssh'),
        ('cmd /c "type %USERPROFILE%\\\\.ssh\\\\id"', f'{HOME}/.ssh/id'),
        ('powershell "cat $env:USERPROFILE/.ssh/id"', f'{HOME}/.ssh/id'),
        ('F=secret/key; cat "$F"', 'secret/key'),
        ('for name in key; do cat secret/$name; done', 'secret/key'),
    ),
)
async def test_the_access_lists_each_path_that_a_word_shows(command: str, path: str) -> None:
    _, access = await describe(command)
    _, below = await describe(command, cwd='sub')

    assert str(PurePath(path)) in access.paths
    assert below.folder == 'sub'
    assert str(PurePath('sub', path)) in below.paths


@pytest.mark.parametrize(
    ('command', 'searched'),
    (
        ('grep -r token .', ['.']),
        ('grep -rn token', ['.']),
        ('grep -R -e token src lib', ['src', 'lib']),
        ('grep --recursive --include "*.py" token src', ['src']),
        ('grep -d recurse token src', ['src']),
        ('grep token notes.txt', []),
        ('grep -rA 3 token src', ['src']),
        ('grep -rA3 token src', ['src']),
        ('rg token', ['.']),
        ('rg token -g "*.py" src', ['src']),
        ('rg --files src', ['src']),
        ('rg -- -x src', ['src']),
        ('ps | rg token', []),
        ('rg token <<< x', []),
        ('ps | rg token src', ['src']),
        ('fd . src', ['src']),
        ('find . -name x', ['.']),
        ('find -L src lib -type f', ['src', 'lib']),
        ('find -name x', ['.']),
        ('find . -maxdepth 1 -name x', []),
        ('cp -r src ../copy', ['src']),
        ('cp -a -t ../copy src lib', ['src', 'lib']),
        ('cp a.txt b.txt', []),
        ('cp -r src/* ../copy', ['src']),
        ('rsync -a src/ host:copy', ['src']),
        ('scp -r src host:', ['src']),
        ('tar czf ../x.tgz src', ['src']),
        ('tar -czf x.tgz -C lib . -C api a', ['lib', 'lib/api/a']),
        ('tar -xzf x.tgz -C src', []),
        ('zip -r x.zip src - ', ['src', '-']),
        ('zip -r x.zip', []),
        ('ls -R', ['.']),
        ('ls -la', []),
        ('tree src > out.txt', ['src']),
        ('cd docs && grep -r token .', ['docs']),
        ('cd "$X" && grep -r token .', ['.']),
        ('sudo grep -r token $X', ['.']),
        ('grep -r token ~/src', [f'{HOME}/src']),
        ('echo grep -r token .', []),
        ('git grep token', ['.']),
        ('git -c a.b=c -C lib grep -n token', ['lib']),
        ('git grep -e token -- src', ['src']),
        ('git status', []),
        ('git --version', []),
        ('rm -rf .. build', ['..', 'build']),
        ('rm a.txt', []),
        ('rm -r docs/* "$HOME/x"', ['docs', f'{HOME}/x']),
        ('chmod -R 700 ..', ['..']),
        ('chmod -R -w ..', ['..']),
        ('chmod 700 ..', []),
        ('chown -R "$USER" ..', ['..']),
        ('chgrp -R --reference a.txt ..', ['..']),
        ('mv docs ../docs', ['docs']),
        ('mv -t ../copy docs lib', ['docs', 'lib']),
        # A changed name with an unknown part is no folder that the text shows.
        ('mv "$f" *.txt docs/$X ../copy', []),
        ('rm -r "$X/build" *.egg-info', []),
    ),
)
async def test_the_access_lists_each_folder_that_a_command_reads_completely(command: str, searched: list[str]) -> None:
    _, access = await describe(command)
    _, below = await describe(command, cwd='sub')

    assert list(access.searched) == [str(PurePath(path)) for path in searched]
    assert list(below.searched) == [str(PurePath('sub', path)) for path in searched]


async def test_a_variable_of_the_process_shows_only_a_path_and_no_secret(mocker: MockerFixture) -> None:
    key_file, other, secret = (str(PurePath(HOME, name)) for name in ('key-file', 'other', 'looks-like-a-path'))
    secrets = {'OPENAI_API_KEY': secret, 'NAME': 'plain-value'}
    mocker.patch.dict(os.environ, {'KEY_FILE': key_file, 'OTHER': other, **secrets})

    _, access = await describe('cat "$KEY_FILE" "$OTHER" "$OPENAI_API_KEY" "$NAME"', env={'OTHER': 'docs/a'})

    assert {key_file, str(PurePath('docs/a'))} <= set(access.paths)
    assert not {other, secret, 'plain-value'} & set(access.paths)
    assert 'plain-value' not in access.model_dump_json()


async def test_the_access_has_no_path_that_no_system_can_open() -> None:
    _, access = await describe(f'cat {"x" * 5000} short')

    assert 'short' in access.paths
    assert max(map(len, access.paths)) < 100
