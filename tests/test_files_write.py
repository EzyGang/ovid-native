import asyncio
from pathlib import Path

import pytest

from ovid_native.files import HashlineEditRequest, WorkspaceFileReadRequest, WorkspaceWriteError, WorkspaceWriteRequest
from ovid_native.workspace.errors import WorkspaceHashlineRejectedError, WorkspacePathError
from ovid_native.workspace.events import WorkspaceChangeEvent
from ovid_native.workspace.policy import WorkspacePolicy
from ovid_native.workspace.service import NativeWorkspaceSession


def test_write_creates_then_overwrites_and_applies_the_parent_policy(tmp_path: Path) -> None:
    async def run() -> None:
        workspace = NativeWorkspaceSession(root=tmp_path)
        events: list[WorkspaceChangeEvent] = []
        workspace.change_events.subscribe(events.append)

        created = await workspace.files.write_file(WorkspaceWriteRequest(path='created.txt', content='one\n'))
        await workspace.files.write_file(WorkspaceWriteRequest(path='nested/deeper/file.txt', content='nested'))
        workspace.edit_policy.update(create_parent_directories=False)
        for path in ('other/file.txt', str(tmp_path.parent / f'{tmp_path.name}-outside' / 'file.txt')):
            with pytest.raises(WorkspaceWriteError, match='mkdir -p'):
                await workspace.files.write_file(WorkspaceWriteRequest(path=path, content='other'))
        with pytest.raises(WorkspacePathError, match='parent is not a directory'):
            await workspace.files.write_file(WorkspaceWriteRequest(path='created.txt/file.txt', content='other'))
        await workspace.files.write_file(WorkspaceWriteRequest(path='nested/sibling.txt', content='sibling'))
        updated = await workspace.files.write_file(WorkspaceWriteRequest(path='created.txt', content='two\r\n'))
        await workspace.close()

        assert (tmp_path / 'created.txt').read_bytes() == b'two\n'
        assert (tmp_path / 'nested/deeper/file.txt').read_text() == 'nested'
        assert (tmp_path / 'nested/sibling.txt').read_text() == 'sibling'
        assert (created.changes[0].file_generation, created.changes[0].revision) == (2, 2)
        assert updated.changes[0].file_generation == 3
        assert updated.changes[0].before_sha256 == created.changes[0].after_sha256
        assert [event.operation for event in events] == ['create', 'create', 'create', 'update']
        assert events[-1].revision == updated.changes[0].revision

    asyncio.run(run())


@pytest.mark.parametrize(
    ('old', 'is_text'),
    ((b'unread\n', True), (b'\x00\xff', False), (b'\xff\n', False), (b'above the limit\n', False)),
    ids=('text', 'binary', 'invalid_utf8', 'above_the_limit'),
)
def test_write_overwrites_a_file_that_was_never_read_and_keeps_its_permissions(
    tmp_path: Path, old: bytes, is_text: bool
) -> None:
    async def run() -> None:
        source = tmp_path / 'source.sh'
        source.write_bytes(old)
        source.chmod(0o750)
        mode = source.stat().st_mode
        workspace = NativeWorkspaceSession(root=tmp_path, policy=WorkspacePolicy(max_observation_file_bytes=8))

        written = await workspace.files.write_file(WorkspaceWriteRequest(path='source.sh', content='new\n'))
        await workspace.close()

        change = written.changes[0]
        assert source.read_bytes() == b'new\n'
        assert source.stat().st_mode == mode
        assert (change.operation, change.before_sha256 is not None) == ('update', is_text)
        assert (change.diff is not None) == is_text
        assert change.observation is not None

    asyncio.run(run())


def test_write_replaces_an_external_change_and_only_its_new_tag_authorizes_an_edit(tmp_path: Path) -> None:
    async def run() -> None:
        source = tmp_path / 'source.txt'
        source.write_text('one\n')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        observed = await workspace.files.read_file(WorkspaceFileReadRequest(path='source.txt'))
        assert observed.observation is not None
        source.write_text('external\n')

        written = await workspace.files.write_file(WorkspaceWriteRequest(path='source.txt', content='two\nthree\n'))
        assert source.read_text() == 'two\nthree\n'
        post = written.post_edit_sources[0]

        def build_edit(tag: str) -> HashlineEditRequest:
            anchor = f'1:{post.lines[0].short_hash}'
            return HashlineEditRequest(
                input=f'*** Begin Patch\n[source.txt#{tag}]\nPUT {anchor}:\n+edited\n*** End Patch\n'
            )

        with pytest.raises(WorkspaceHashlineRejectedError):
            await workspace.files.apply_hashline(build_edit(observed.observation.tag))
        assert source.read_text() == 'two\nthree\n'
        await workspace.files.apply_hashline(build_edit(post.observation.tag))
        assert source.read_text() == 'edited\nthree\n'
        await workspace.close()

    asyncio.run(run())


def test_write_rejects_a_folder_and_a_symlink_without_a_change(tmp_path: Path) -> None:
    async def run() -> None:
        kept = tmp_path / 'folder' / 'kept.txt'
        kept.parent.mkdir()
        kept.write_text('kept\n')
        (tmp_path / 'link.txt').symlink_to(kept)
        workspace = NativeWorkspaceSession(root=tmp_path)

        with pytest.raises(WorkspacePathError, match='path is not a regular file: folder'):
            await workspace.files.write_file(WorkspaceWriteRequest(path='folder', content='new\n'))
        with pytest.raises(WorkspacePathError, match=r'cannot traverse symlinks: link\.txt'):
            await workspace.files.write_file(WorkspaceWriteRequest(path='link.txt', content='new\n'))
        await workspace.close()

        assert kept.read_text() == 'kept\n'
        assert (tmp_path / 'link.txt').is_symlink()

    asyncio.run(run())
