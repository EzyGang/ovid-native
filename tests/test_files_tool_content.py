from pathlib import Path
from typing import cast

from read_support import create_core_read
from shell_support import build_context
from tool_support import create_edit_toolset

from ovid_native.files import (
    ApplyPatchEditRequest,
    EditMode,
    EditPolicy,
    ReplaceEditRequest,
    WorkspaceFileReadRequest,
    WorkspaceMoveRequest,
)
from ovid_native.files.edit_tools import build_tool_edit_result
from ovid_native.workspace.evidence import capture_source_presentation
from ovid_native.workspace.policy import WorkspacePolicy
from ovid_native.workspace.service import NativeWorkspaceSession


async def test_read_content_reports_uneditable_files_and_failed_targets(tmp_path: Path) -> None:
    (tmp_path / 'large.txt').write_bytes(b'one\ntwo\n')
    (tmp_path / 'small.txt').write_bytes(b'ok\n')
    async with NativeWorkspaceSession(
        root=tmp_path,
        policy=WorkspacePolicy(max_observation_file_bytes=4),
        edit_mode=EditMode.HASHLINE,
    ) as workspace:
        read = create_core_read(workspace)

        large, large_metadata = await read('large.txt')
        partial, partial_metadata = await read('large.txt; missing.txt')
        complete, _ = await read('large.txt; small.txt')

        assert large.splitlines() == [
            '[large.txt]',
            '1:one',
            '2:two',
            '[Not editable: 8 bytes exceeds the 4-byte edit limit]',
        ]
        assert (large_metadata['editable'], large_metadata['observations']) == (False, [])
        assert partial.endswith('\n\n[1 of 2 targets failed]')
        assert partial_metadata['failed_targets'] == 1
        assert 'targets failed' not in complete


async def test_edit_content_reports_fuzzy_matches_and_unrendered_changes(tmp_path: Path) -> None:
    (tmp_path / 'source.txt').write_text('load user record\nreturn result\n')
    (tmp_path / 'old.txt').write_text('old\n')
    async with NativeWorkspaceSession(
        root=tmp_path,
        edit_policy=EditPolicy(allow_fuzzy_replace=True, fuzzy_replace_threshold=0.8),
        edit_mode=EditMode.REPLACE,
    ) as workspace:
        for path in ('source.txt', 'old.txt'):
            await workspace.files.read_file(WorkspaceFileReadRequest(path=path))
        toolset = create_edit_toolset(workspace)
        replace = (await toolset.get_tools(build_context().run))[0]

        fuzzy = await replace.execute(
            build_context(),
            ReplaceEditRequest(path='source.txt', old_string='load usr record', new_string='load account record'),
        )
        workspace.edit_mode.set(EditMode.APPLY_PATCH)
        apply_patch = (await toolset.get_tools(build_context().run))[0]
        patch = (
            '*** Begin Patch\n*** Update File: source.txt\n@@\n-return result\n+return 1\n*** Delete File: old.txt\n'
        )
        patched = await apply_patch.execute(build_context(), ApplyPatchEditRequest(input=f'{patch}*** End Patch'))

        confidence = fuzzy.metadata['confidence']
        assert fuzzy.metadata['matching_strategy'] == 'fuzzy'
        assert cast(str, fuzzy.content).endswith(
            f'\n\n[Fuzzy match applied with confidence {confidence:.2f}. Check the edited lines]'
        )
        assert cast(str, patched.content).startswith('[source.txt]')
        assert cast(str, patched.content).endswith('\n\ndelete: old.txt')
        assert [change['diff'] for change in patched.metadata['changes']] == [
            {
                'removed_lines': 1,
                'added_lines': 1,
                'rows': [
                    {'kind': 'removed', 'line_number': 2, 'text': 'return result'},
                    {'kind': 'added', 'line_number': 2, 'text': 'return 1'},
                ],
            },
            {'removed_lines': 1, 'added_lines': 0, 'rows': [{'kind': 'removed', 'line_number': 1, 'text': 'old'}]},
        ]


async def test_edit_content_reports_moves_and_incomplete_commits(tmp_path: Path) -> None:
    (tmp_path / 'source.txt').write_text('one\n')
    async with NativeWorkspaceSession(root=tmp_path) as workspace:
        presentation = capture_source_presentation('apply_patch', 1)
        await workspace.files.read_file(WorkspaceFileReadRequest(path='source.txt'))

        moved = await workspace.files.move_file(WorkspaceMoveRequest(path='source.txt', destination='moved.txt'))
        unrendered = moved.model_copy(update={'post_edit_sources': ()})
        incomplete = build_tool_edit_result(moved.model_copy(update={'commit_complete': False}), presentation)

        assert build_tool_edit_result(moved, presentation).content == '[moved.txt]\n1:one'
        assert build_tool_edit_result(unrendered, presentation).content == 'move: source.txt -> moved.txt'
        assert incomplete.content == (
            '[moved.txt]\n1:one\n\n'
            '[Commit incomplete: only the changes shown were written. Reread the files before you retry]'
        )
        assert incomplete.metadata['commit_complete'] is False
