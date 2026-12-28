import asyncio
from pathlib import Path

from pytest_mock import MockerFixture

from ovid_native.fff import FffConfig, FffEngine, FffFindResult, FffPathMatch, PathCompletion, complete_path


def test_a_text_finds_fuzzy_paths_and_a_folder_text_lists_the_folder(tmp_path: Path) -> None:
    (tmp_path / 'src' / 'app').mkdir(parents=True)
    (tmp_path / 'src' / 'app' / 'model.rs').write_text('fn main() {}\n')
    (tmp_path / '1 2').mkdir()
    (tmp_path / '1 2' / '3.txt').write_text('three\n')

    async def run() -> dict[str, list[str]]:
        async with FffEngine(root=tmp_path, config=FffConfig(watch=False)) as engine:
            await engine.wait_ready(timeout_seconds=10.0)
            texts = ('modrs', 'src/', 'app/', 'src/app/model.rs', 'zzqx', '', '@', '1 2/', 'a[/')
            return {text: sorted(match.path for match in (await complete_path(engine, text)).matches) for text in texts}

    found = asyncio.run(run())

    assert found['modrs'] == ['src/app/model.rs']
    assert found['src/'] == ['src/app/', 'src/app/model.rs']
    assert 'src/app/model.rs' in found['app/']
    assert all(found[text] == [] for text in ('src/app/model.rs', 'zzqx', '', '@', '1 2/', 'a[/'))


def test_the_limit_and_an_incomplete_index_pass_through(mocker: MockerFixture) -> None:
    match = FffPathMatch(path='model.rs', kind='file', exact_match=False)
    find = mocker.AsyncMock(
        return_value=FffFindResult(matches=(match,), total_matches=1, next_offset=None, index_complete=False)
    )

    completion = asyncio.run(complete_path(mocker.Mock(find=find), 'model', limit=3))

    assert completion == PathCompletion(matches=(match,), index_complete=False)
    assert find.await_args.args[0].limit == 3
