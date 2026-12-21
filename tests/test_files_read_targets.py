import pytest

from ovid_native.files import (
    ReadLineRange,
    WorkspaceDirectoryTreeLine,
    WorkspaceReadDirectoryTreeResult,
    WorkspaceReadFileResult,
)
from ovid_native.files.read_results import render_directory_read, render_file_read
from ovid_native.files.read_targets import (
    MAX_READ_RANGES,
    MAX_READ_TARGETS,
    format_selector,
    parse_read_target,
    plan_read_target,
    split_read_targets,
)
from ovid_native.workspace.errors import WorkspaceReadError
from ovid_native.workspace.evidence import capture_source_presentation


def test_read_target_parser_rejects_ambiguous_or_excessive_inputs() -> None:
    assert split_read_targets('one; two') == ('one', 'two')
    with pytest.raises(WorkspaceReadError, match='cannot be empty'):
        split_read_targets('one;;two')
    with pytest.raises(WorkspaceReadError, match='at most'):
        split_read_targets(';'.join(f'{index}.txt' for index in range(MAX_READ_TARGETS + 1)))

    assert parse_read_target('name:value').path == 'name:value'
    assert parse_read_target('name:').path == 'name:'
    with pytest.raises(WorkspaceReadError, match='does not include a path'):
        parse_read_target(':1')
    with pytest.raises(WorkspaceReadError, match='either inline'):
        parse_read_target('name:1', (ReadLineRange(start=1, end=1),))
    with pytest.raises(WorkspaceReadError, match='Invalid read selector'):
        parse_read_target('name:1+x')
    with pytest.raises(WorkspaceReadError, match='cannot precede'):
        parse_read_target('name:5-3')
    assert parse_read_target('name:10-20,15-30,1-3').ranges == (
        ReadLineRange(start=1, end=3),
        ReadLineRange(start=10, end=30),
    )
    assert parse_read_target('name:1,500,80').ranges == (
        ReadLineRange(start=1, end=379),
        ReadLineRange(start=500),
    )
    selector = ','.join(str(index * 2 + 1) for index in range(MAX_READ_RANGES + 1))
    with pytest.raises(WorkspaceReadError, match='at most'):
        parse_read_target(f'name:{selector}')

    empty_plan = plan_read_target(parse_read_target('name:1-3'), 0)
    assert empty_plan.ranges == ()
    assert format_selector('name', (ReadLineRange(start=5),)) == 'name:5'


def test_read_renderers_cover_directory_limits_and_deferred_ranges() -> None:
    lines = tuple(
        WorkspaceDirectoryTreeLine(
            depth=0,
            name=f'entry-{index}',
            kind='directory' if index == 1 else 'file',
        )
        for index in range(1, 302)
    )
    result = WorkspaceReadDirectoryTreeResult(
        path='.',
        lines=lines,
        child_limit=12,
        scanned_entries=301,
        limited_directories=0,
        omitted_entries=0,
        scan_truncated=False,
    )
    open_target = plan_read_target(parse_read_target('.:1'), 3_000)
    rendered = render_directory_read(result, open_target, 50_000)
    assert 'entry-1/' in rendered.content
    assert rendered.content.endswith('[Read limit reached. Continue with .:301-301]')

    selected = plan_read_target(parse_read_target('.:1-2,4-5'), 3_000)
    partial = render_directory_read(result, selected, 26)
    whole_ranges = render_directory_read(result, selected, 18)
    assert partial.content.splitlines() == [
        '[.]',
        'entry-1/',
        'entry-2',
        'entry-4',
        '[Read limit reached. Continue with .:5-5]',
    ]
    assert whole_ranges.content.splitlines()[1:] == ['entry-1/', 'entry-2', '[Read limit reached. Continue with .:4-5]']

    unmatched = render_directory_read(
        result.model_copy(update={'lines': lines[:1], 'scanned_entries': 1}),
        plan_read_target(parse_read_target('.:999'), 3_000),
        50_000,
    )
    assert unmatched.content.endswith('[No entries found for 999; directory tree has 1 lines]')

    hierarchical = render_directory_read(
        WorkspaceReadDirectoryTreeResult(
            path='src',
            lines=(
                WorkspaceDirectoryTreeLine(depth=0, name='pkg', kind='directory'),
                *(WorkspaceDirectoryTreeLine(depth=1, name=f'child-{index:02}', kind='file') for index in range(11)),
                WorkspaceDirectoryTreeLine(depth=1, name='', kind='omitted', omitted_entries=2),
                WorkspaceDirectoryTreeLine(depth=1, name='child-13', kind='file'),
            ),
            child_limit=12,
            scanned_entries=15,
            limited_directories=1,
            omitted_entries=2,
            scan_truncated=False,
        ),
        plan_read_target(parse_read_target('src'), 3_000),
        50_000,
    )
    assert hierarchical.content.splitlines()[:4] == [
        '[src]',
        'pkg/',
        '  child-00',
        '  child-01',
    ]
    assert '  … 2 more' in hierarchical.content
    assert hierarchical.content.endswith(
        '[Some directories were abbreviated to 12 children. Read a subdirectory path to expand it]'
    )
    assert hierarchical.metadata['limited_directories'] == 1
    assert hierarchical.metadata['omitted_entries'] == 2

    truncated = render_directory_read(
        result.model_copy(update={'lines': lines[:1], 'scanned_entries': 1, 'scan_truncated': True}),
        plan_read_target(parse_read_target('.:1-1'), 3_000),
        50_000,
    )
    assert truncated.metadata['truncation'] == {
        'reasons': ['directory_limit'],
        'continuations': [],
    }

    deferred = plan_read_target(parse_read_target('source.txt:1-3'), 0)
    file_result = WorkspaceReadFileResult(
        path='source.txt',
        observation=None,
        lines=(),
        total_lines=3,
        complete_presentation=False,
        editable=False,
        total_bytes=5,
        observation_limit=4,
        serialization=None,
    )
    rendered_file = render_file_read(file_result, capture_source_presentation('apply_patch', 1), deferred)
    assert rendered_file.content.endswith('[Read limit reached. Continue with source.txt:1-3]')
