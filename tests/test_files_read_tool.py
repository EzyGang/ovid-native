import asyncio
import re
from pathlib import Path

import pytest
from ovid_core.errors import ToolExecutionError
from ovid_core.read import ResourceLimits
from pytest_mock import MockerFixture
from read_support import create_core_read

from ovid_native.files import HashlineEditRequest, WorkspaceFileReadRequest
from ovid_native.workspace.errors import WorkspaceHashlineRejectedError
from ovid_native.workspace.policy import WorkspacePolicy
from ovid_native.workspace.service import NativeWorkspaceSession


async def test_read_tool_supports_inline_ranges_and_bounded_continuations(tmp_path: Path) -> None:
    source = tmp_path / 'source.txt'
    source.write_text(''.join(f'line-{number}\n' for number in range(1, 401)))
    async with NativeWorkspaceSession(root=tmp_path) as workspace:
        read = create_core_read(workspace)

        bounded, bounded_metadata = await read('source.txt:5')
        bounded_lines = bounded.splitlines()
        assert bounded_lines[1] == '5:line-5'
        assert bounded_lines[-2] == '304:line-304'
        assert bounded_lines[-1] == '[Read limit reached. Continue with source.txt:305-400]'
        assert bounded_metadata['returned_lines'] == 300
        assert bounded_metadata['truncation'] == {
            'reasons': ['line_limit'],
            'continuations': ['source.txt:305-400'],
        }

        for selector in ('5-7', '5+3'):
            selected, selected_metadata = await read(f'source.txt:{selector}')
            assert selected.splitlines()[1:] == ['5:line-5', '6:line-6', '7:line-7']
            assert selected_metadata['truncated'] is False
        separate, separate_metadata = await read('source.txt:1,80')
        assert separate.splitlines()[1:3] == ['1:line-1', '2:line-2']
        assert '80:line-80' in separate.splitlines()
        assert separate_metadata['truncation'] == {'reasons': ['line_limit'], 'continuations': ['source.txt:301-400']}

        disjoint, _ = await read('source.txt:2-3,399-400')
        assert disjoint.splitlines()[1:] == [
            '2:line-2',
            '3:line-3',
            '…',
            '399:line-399',
            '400:line-400',
        ]
        unmatched, unmatched_metadata = await read('source.txt:999')
        assert unmatched.splitlines() == [
            '[source.txt]',
            '[No lines found for 999; file has 400 lines]',
        ]
        assert unmatched_metadata['unmatched_ranges'] == [[999, None]]


async def test_file_urls_plain_paths_and_window_arguments_read_the_same_lines(tmp_path: Path) -> None:
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'app.py').write_text(''.join(f'line-{number}\n' for number in range(1, 21)))
    async with NativeWorkspaceSession(root=tmp_path) as workspace:
        read = create_core_read(workspace)

        url = await read.execute_read('file://src/app.py:1-10')
        path = await read.execute_read('src/app.py:1-10')
        window = await read('src/app.py', offset=3, limit=2)
        open_window = await read('src/app.py', offset=19)
        with pytest.raises(ToolExecutionError, match='Use either inline read selectors or offset and limit, not both'):
            await read('src/app.py:1-2', offset=1)

        assert url.content == path.content == '\n'.join(['[src/app.py]', *(f'{n}:line-{n}' for n in range(1, 11))])
        assert url.metadata['resource'] == path.metadata['resource']
        assert (path.metadata['offset'], path.metadata['total'], path.metadata['immutable']) == (1, 20, False)
        assert window[0] == '[src/app.py]\n3:line-3\n4:line-4'
        assert open_window[0] == '[src/app.py]\n19:line-19\n20:line-20'


async def test_long_reads_fit_the_output_limit_and_observe_only_the_returned_lines(tmp_path: Path) -> None:
    (tmp_path / 'big.txt').write_text(''.join(f'{"x" * 40}{number}\n' for number in range(1, 401)))
    (tmp_path / 'tree').mkdir()
    for index in range(200):
        (tmp_path / 'tree' / f'{"entry" * 8}-{index:03}.txt').write_text('')
    async with NativeWorkspaceSession(root=tmp_path, edit_mode='hashline') as workspace:
        read = create_core_read(workspace, limits=ResourceLimits(output_chars=4_000))
        async with NativeWorkspaceSession(root=tmp_path) as other:
            hashes = [
                line.short_hash
                for line in (await other.files.read_file(WorkspaceFileReadRequest(path='big.txt'))).lines
            ]

        result = await read.execute_read('big.txt')
        tree, tree_metadata = await read('tree')
        content = str(result.content)
        rows = content.splitlines()
        last = int(rows[-2].split(':', 1)[0])
        locator = f'{last + 1}:{hashes[last]}'
        patch = f'*** Begin Patch\n{rows[0]}\nPUT {locator}.={locator}:\n+x\n*** End Patch\n'

        assert len(content) <= 4_000
        assert rows[-1] == f'[Read limit reached. Continue with big.txt:{last + 1}-300]'
        assert (result.metadata['truncated'], result.metadata['resource']['visible_ranges']) == (True, [[1, last]])
        assert result.metadata['resource']['observations'][0]['visible_ranges'] == [[1, last]]
        with pytest.raises(WorkspaceHashlineRejectedError, match=f'big.txt:{last + 1}'):
            await workspace.files.apply_hashline(HashlineEditRequest(input=patch))
        assert len(tree) <= 4_000
        assert tree.splitlines()[-1].startswith('[Read limit reached. Continue with tree:')
        assert tree_metadata['truncation']['reasons'] == ['line_limit']


async def test_read_tool_combines_targets_and_keeps_partial_failures(tmp_path: Path) -> None:
    (tmp_path / 'one.txt').write_text('one\nsecond\n')
    (tmp_path / 'two.txt').write_text('first\ntwo\n')
    (tmp_path / 'literal;name.txt').write_text('literal\n')
    async with NativeWorkspaceSession(root=tmp_path) as workspace:
        read = create_core_read(workspace)

        content, metadata = await read('one.txt:1; missing.txt; one.txt:1+x; two.txt:2-2')
        assert '[one.txt]\n1:one' in content
        assert '[Could not read missing.txt: cannot inspect missing.txt:' in content
        assert '[Could not read one.txt:1+x: Invalid read selector' in content
        assert '[two.txt]\n2:two' in content
        assert metadata['kind'] == 'multi'
        assert metadata['target_count'] == 4
        assert metadata['successful_targets'] == 2
        assert metadata['failed_targets'] == 2

        literal, literal_metadata = await read('literal;name.txt')
        assert literal.splitlines() == ['[literal;name.txt]', '1:literal']
        assert literal_metadata['kind'] == 'file'


async def test_read_tool_splits_targets_after_a_selector_of_the_first_target(tmp_path: Path) -> None:
    (tmp_path / 'ui').mkdir()
    (tmp_path / 'ui' / 'client.tsx').write_text('one\ntwo\nthree\n')
    (tmp_path / 'ui' / 'panel.tsx').write_text('panel\n')
    (tmp_path / 'app' / '[id]').mkdir(parents=True)
    (tmp_path / 'app' / '[id]' / 'route.ts').write_text('route\n')
    async with NativeWorkspaceSession(root=tmp_path) as workspace:
        read = create_core_read(workspace)

        content, metadata = await read('ui/client.tsx:2-3;ui/panel.tsx;app/[id]/route.ts')

        assert content.split('\n\n') == [
            '[ui/client.tsx]\n2:two\n3:three',
            '[ui/panel.tsx]\n1:panel',
            '[app/[id]/route.ts]\n1:route',
        ]
        assert metadata['successful_targets'] == 3


@pytest.mark.parametrize(
    ('path', 'diagnostic'),
    [
        ('missing.txt', 'cannot inspect missing.txt'),
        ('source.txt:1+x', 'Invalid read selector'),
        ('../outside.txt', 'must remain relative'),
        ('source.txt;;missing.txt', 'cannot be empty'),
        ('binary;name.bin', 'binary content. Read it with a command or a tool that converts it to text'),
    ],
)
async def test_read_tool_fails_expected_errors_and_allows_later_reads(
    tmp_path: Path, path: str, diagnostic: str
) -> None:
    (tmp_path / 'source.txt').write_text('recovered\n')
    (tmp_path / 'binary;name.bin').write_bytes(b'\x00binary')
    async with NativeWorkspaceSession(root=tmp_path) as workspace:
        read = create_core_read(workspace)

        with pytest.raises(ToolExecutionError, match=f'Could not read .*{re.escape(diagnostic)}'):
            await read(path)
        recovered, recovered_metadata = await read('source.txt')
        assert recovered_metadata['status'] == 'ok'
        assert '1:recovered' in recovered


@pytest.mark.parametrize('error', [RuntimeError('implementation bug'), asyncio.CancelledError()])
async def test_read_tool_propagates_unexpected_errors_and_cancellation(
    tmp_path: Path, mocker: MockerFixture, error: BaseException
) -> None:
    async with NativeWorkspaceSession(root=tmp_path) as workspace:
        mocker.patch.object(workspace.files, 'read_file', side_effect=error)

        with pytest.raises(type(error)):
            await create_core_read(workspace)('source.txt')


async def test_read_tool_reports_byte_limits_and_empty_files(tmp_path: Path) -> None:
    (tmp_path / 'source.txt').write_text('one\ntwo\nthree\nfour\nfive\n')
    (tmp_path / 'empty.txt').write_text('')
    async with NativeWorkspaceSession(
        root=tmp_path,
        policy=WorkspacePolicy(max_read_bytes=3),
    ) as workspace:
        read = create_core_read(workspace)

        partial, partial_metadata = await read('source.txt:1-3')
        assert partial.splitlines() == [
            '[source.txt]',
            '1:one',
            '[Read limit reached. Continue with source.txt:2-3]',
        ]
        assert partial_metadata['truncation'] == {
            'reasons': ['byte_limit'],
            'continuations': ['source.txt:2-3'],
        }

        _, disjoint_metadata = await read('source.txt:1-2,4-5')
        assert disjoint_metadata['truncation'] == {
            'reasons': ['byte_limit'],
            'continuations': ['source.txt:2-2,4-5'],
        }

        workspace.policy.update(max_read_bytes=2)
        oversized_line, _ = await read('source.txt:1-1')
        assert oversized_line.splitlines() == [
            '[source.txt]',
            '[Line 1 exceeds the read byte limit and was not rendered]',
        ]
        empty, _ = await read('empty.txt')
        assert empty.splitlines() == ['[empty.txt]', '[empty file]']


async def test_read_tool_renders_directories_as_a_tree(tmp_path: Path) -> None:
    (tmp_path / 'src' / 'pkg').mkdir(parents=True)
    (tmp_path / 'src' / 'pkg' / 'module.py').write_text('value = 1\n')
    (tmp_path / 'src' / 'root.py').write_text('value = 2\n')
    async with NativeWorkspaceSession(root=tmp_path) as workspace:
        read = create_core_read(workspace)

        directory, metadata = await read('src')
        nested, _ = await read('file://src/pkg')

        assert directory.splitlines() == ['[src]', 'pkg/', 'root.py']
        assert nested.splitlines() == ['[src/pkg]', 'module.py']
        assert metadata['tree_lines'] == 2
        assert metadata['limited_directories'] == 0
