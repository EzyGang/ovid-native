import asyncio
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from ovid_native.fff import (
    FffClosedError,
    FffConfig,
    FffConstraints,
    FffEngine,
    FffFindRequest,
    FffGrepRequest,
    FffLimitError,
    FffMultiGrepRequest,
    FffPatternError,
    FffRuntimeError,
)


def _write_fixture(root: Path) -> None:
    (root / 'credential_resolver.py').write_text('class CredentialResolver:\n    pass\n')
    (root / 'variants.txt').write_text('credential_resolver\ncredentialResolver\na+b\n')


def test_engine_searches_and_closes(tmp_path: Path) -> None:
    async def run() -> None:
        _write_fixture(tmp_path)
        engine = FffEngine(root=tmp_path, config=FffConfig(watch=False))
        ready = await engine.wait_ready(timeout_seconds=10.0)
        await engine.rescan()
        ready = await engine.wait_ready()
        found = await engine.find(FffFindRequest(query='credentail resolver'))
        grep = await engine.grep(FffGrepRequest(query='CredentialResolver', mode='plain'))
        multi = await engine.grep_multiple(FffMultiGrepRequest(patterns=('credential_resolver', 'a+b')))
        await engine.close()

        assert ready.state == 'ready'
        assert found.matches[0].path == 'credential_resolver.py'
        assert grep.matches[0].column == 7
        assert grep.matches[0].is_definition
        assert len(multi.matches) == 2
        with pytest.raises(FffClosedError):
            await engine.get_status()
        with pytest.raises(FffClosedError):
            await engine.find(FffFindRequest(query='resolver'))

    asyncio.run(run())


def test_invalid_regex_is_not_literal_fallback(tmp_path: Path) -> None:
    async def run() -> None:
        _write_fixture(tmp_path)
        async with FffEngine(root=tmp_path, config=FffConfig(watch=False)) as engine:
            with pytest.raises(FffPatternError):
                await engine.grep(FffGrepRequest(query='[', mode='regex'))

    asyncio.run(run())


def test_grep_searches_absolute_include_paths_inside_and_outside_the_workspace(tmp_path: Path) -> None:
    async def run() -> None:
        workspace, outside = tmp_path / 'workspace', tmp_path / 'outside'
        workspace.mkdir()
        outside.mkdir()
        _write_fixture(workspace)
        (outside / 'template.py').write_text('class CredentialResolver:\n')
        include = (str(outside / 'template.py'), str(workspace / 'credential_resolver.py'))
        async with FffEngine(root=workspace, config=FffConfig(watch=False)) as engine:
            await engine.wait_ready()
            result = await engine.grep(
                FffGrepRequest(query='CredentialResolver', constraints=FffConstraints(include=include))
            )

        paths = [match.path for match in result.matches]
        assert paths == ['credential_resolver.py', (outside / 'template.py').as_posix()]

    asyncio.run(run())


def test_limit_error_names_each_exceeded_limit(tmp_path: Path) -> None:
    async def run() -> None:
        _write_fixture(tmp_path)
        async with FffEngine(root=tmp_path, config=FffConfig(watch=False)) as engine:
            with pytest.raises(FffLimitError) as raised:
                await engine.grep(FffGrepRequest(query='credential', mode='plain', limit=200, matches_per_file=1000))

        assert 'matches_per_file 1000 > 100' in str(raised.value)
        assert 'limit + matches_per_file - 1 1199 >' in str(raised.value)

    asyncio.run(run())


def test_runtime_errors_map_to_public_type(tmp_path: Path, mocker: MockerFixture) -> None:
    engine = FffEngine(root=tmp_path, config=FffConfig(watch=False))
    failure = mocker.patch('ovid_native.fff.engine._native.get_fff_status')
    native_error = __import__(
        'ovid_native._native',
        fromlist=['NativeFffRuntimeError'],
    ).NativeFffRuntimeError
    failure.side_effect = native_error('runtime failed')

    with pytest.raises(FffRuntimeError, match='runtime failed'):
        asyncio.run(engine.get_status())
