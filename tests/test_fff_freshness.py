import asyncio
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from ovid_native import _native
from ovid_native.ast.models import AstRewriteApplyRequest, AstRewriteOperation, AstRewritePreviewRequest, AstScanOptions
from ovid_native.command.engine import CommandEngine
from ovid_native.command.models import WorkspaceCommandRequest
from ovid_native.fff import FffConfig, FffEngine, FffFindRequest, FffGrepRequest
from ovid_native.fff._changes import FffChangeQueue
from ovid_native.files.models import (
    ReplaceEditRequest,
    WorkspaceCreateRequest,
    WorkspaceDeleteRequest,
    WorkspaceMoveRequest,
    WorkspaceReadRequest,
)
from ovid_native.workspace._native_workspace import create_native_workspace
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.events import NativeWorkspaceChangeEvents, WorkspaceChangeEvent
from ovid_native.workspace.models import WorkspaceFffProvider, WorkspaceSessionId
from ovid_native.workspace.service import NativeWorkspaceSession


def test_watch_mode_applies_native_edits_before_each_grep_without_rescan(tmp_path: Path, mocker: MockerFixture) -> None:
    for index in range(20):
        (tmp_path / f'file{index}.txt').write_text(f'old_{index}\n')
    rescan = mocker.spy(_native, 'rescan_fff_index')

    async def run() -> list[list[str]]:
        session = NativeWorkspaceSession(root=tmp_path)
        found: list[list[str]] = []
        try:
            await session.fff.wait_ready(timeout_seconds=10.0)
            for index in range(20):
                path = f'file{index}.txt'
                await session.files.read(WorkspaceReadRequest(path=path))
                await session.files.replace(
                    ReplaceEditRequest(path=path, old_string=f'old_{index}', new_string=f'new_{index}')
                )
                result = await session.fff.grep(FffGrepRequest(query=f'new_{index}', mode='plain'))
                found.append([match.path for match in result.matches])
        finally:
            await session.close()
        return found

    assert asyncio.run(run()) == [[f'file{index}.txt'] for index in range(20)]
    assert rescan.call_count == 0


def test_watch_mode_applies_created_moved_and_deleted_files(tmp_path: Path, mocker: MockerFixture) -> None:
    rescan = mocker.spy(_native, 'rescan_fff_index')

    async def run() -> tuple[list[str], list[str], list[str]]:
        session = NativeWorkspaceSession(root=tmp_path)
        try:
            await session.fff.wait_ready(timeout_seconds=10.0)
            await session.files.create_file(WorkspaceCreateRequest(path='created.txt', content='token\n'))
            created = await _find(session.fff, 'txt')
            await session.files.move_file(WorkspaceMoveRequest(path='created.txt', destination='moved.txt'))
            moved = await _find(session.fff, 'txt')
            await session.files.delete_file(WorkspaceDeleteRequest(path='moved.txt'))
            deleted = await _find(session.fff, 'txt')
        finally:
            await session.close()
        return created, moved, deleted

    assert asyncio.run(run()) == (['created.txt'], ['moved.txt'], [])
    assert rescan.call_count == 0


def test_rejected_index_update_falls_back_to_one_rescan(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / 'notes.txt').write_text('before\n')
    mocker.patch.object(_native, 'update_fff_paths', return_value=False)
    rescan = mocker.spy(_native, 'rescan_fff_index')

    async def run() -> list[str]:
        session = NativeWorkspaceSession(root=tmp_path)
        try:
            await session.fff.wait_ready(timeout_seconds=10.0)
            await session.files.read(WorkspaceReadRequest(path='notes.txt'))
            await session.files.replace(ReplaceEditRequest(path='notes.txt', old_string='before', new_string='after'))
            result = await session.fff.grep(FffGrepRequest(query='after', mode='plain'))
        finally:
            await session.close()
        return [match.path for match in result.matches]

    assert asyncio.run(run()) == ['notes.txt']
    assert rescan.call_count == 1


def test_unreported_revision_change_settles_without_rescan(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / 'sample.py').write_text("print('x')\n")
    rescan = mocker.spy(_native, 'rescan_fff_index')
    preview = AstRewritePreviewRequest(
        operations=(AstRewriteOperation(pattern='print($A)', replacement='logger.info($A)'),),
        scan=AstScanOptions(paths=('sample.py',)),
        language='python',
    )

    async def run() -> list[str]:
        session = NativeWorkspaceSession(root=tmp_path)
        try:
            await session.fff.wait_ready(timeout_seconds=10.0)
            proposal = await session.ast.preview_rewrite(preview)
            await session.ast.apply_rewrite(AstRewriteApplyRequest(proposal_id=proposal.proposal_id))
            result = await session.fff.grep(FffGrepRequest(query='logger.info', mode='plain'))
        finally:
            await session.close()
        return [match.path for match in result.matches]

    assert asyncio.run(run()) == ['sample.py']
    assert rescan.call_count == 0


@pytest.mark.parametrize('config', (FffConfig(watch=False), FffConfig(refresh='rescan')))
def test_rescan_mode_rescans_once_per_revision_change(tmp_path: Path, mocker: MockerFixture, config: FffConfig) -> None:
    rescan = mocker.spy(_native, 'rescan_fff_index')

    async def run() -> tuple[list[str], list[str]]:
        native = create_native_workspace(tmp_path, error=WorkspaceConfigurationError)
        events = NativeWorkspaceChangeEvents(session_id=WorkspaceSessionId('rescan'))
        engine = FffEngine._create_from_workspace(native, config=config, change_events=events)
        commands = CommandEngine(native, root=tmp_path, change_events=events)
        try:
            await engine.wait_ready(timeout_seconds=10.0)
            await _find(engine, 'txt')
            await commands.execute(WorkspaceCommandRequest(command='echo one > first.txt'))
            first = await _find(engine, 'txt')
            await commands.execute(WorkspaceCommandRequest(command='echo two > second.txt'))
            await commands.execute(WorkspaceCommandRequest(command='echo three > third.txt'))
            second = await _find(engine, 'txt')
            await _find(engine, 'txt')
        finally:
            await commands.close()
            await engine.close()
        return first, second

    assert asyncio.run(run()) == (['first.txt'], ['first.txt', 'second.txt', 'third.txt'])
    assert rescan.call_count == 2


def test_change_queue_keeps_event_order_and_tracks_reported_revisions() -> None:
    queue = FffChangeQueue()
    for operation, path, destination, revision in (
        ('create', 'a.txt', None, 2),
        ('update', 'b.txt', None, 3),
        ('delete', 'c.txt', None, 4),
        ('move', 'd.txt', 'e.txt', 5),
        ('move', 'f.txt', None, 6),
    ):
        queue.record(_build_event(operation, path, destination, revision))

    pending = queue.take()
    queue.record(_build_event('invalidate', '.', None, 7))
    invalidated = queue.take()

    assert pending.paths == [
        ('a.txt', False),
        ('b.txt', False),
        ('c.txt', True),
        ('d.txt', True),
        ('e.txt', False),
        ('f.txt', True),
    ]
    assert (pending.reported_revision, pending.settle_from) == (6, None)
    assert (invalidated.paths, invalidated.reported_revision) == ([], 7)
    assert invalidated.settle_from is not None
    assert queue.take().settle_from is None


async def _find(engine: WorkspaceFffProvider, query: str) -> list[str]:
    result = await engine.find(FffFindRequest(query=query))
    return sorted(match.path for match in result.matches)


def _build_event(operation: str, path: str, destination: str | None, revision: int) -> WorkspaceChangeEvent:
    return WorkspaceChangeEvent.model_validate(
        {
            'session_id': 'queue',
            'path': path,
            'operation': operation,
            'destination': destination,
            'generation': 1,
            'revision': revision,
        }
    )
