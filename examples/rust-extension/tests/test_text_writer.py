import asyncio
import datetime
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast

import pytest
from ovid_native import _native
from ovid_native.fff import FffGrepRequest
from ovid_native.files.models import WorkspaceCreateRequest
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.events import WorkspaceChangeEvent
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.service import NativeWorkspaceSession
from pytest_mock import MockerFixture

from acme_text_writer import _native as writer_native
from acme_text_writer.writer import TextWriter


class CapsuleOwner:
    def __init__(self, capsule: object) -> None:
        self.capsule = capsule

    def __ovid_capsule__(self) -> object:
        return self.capsule


def test_rust_writes_raise_the_revision_and_publish_change_events(tmp_path: Path) -> None:
    session = _create_session(tmp_path)
    writer = session.get_extension('acme.text_writer', TextWriter)
    workspace = session.get_extension_workspace_v1().workspace
    events: list[WorkspaceChangeEvent] = []
    session.change_events.subscribe(events.append)
    before = _native.get_workspace_revision(workspace)

    created = asyncio.run(writer.write_text('notes.txt', 'first\n'))
    updated = asyncio.run(writer.write_text('./notes.txt', 'second\n'))

    assert (tmp_path / 'notes.txt').read_text() == 'second\n'
    assert (created.operation, updated.operation) == ('create', 'update')
    assert _native.get_workspace_revision(workspace) == updated.revision == before + 2
    assert [(event.path, event.operation, event.generation, event.revision) for event in events] == [
        ('notes.txt', 'create', 2, before + 1),
        ('notes.txt', 'update', 3, before + 2),
    ]
    asyncio.run(session.close())


def test_fff_watch_mode_receives_the_published_change(tmp_path: Path, mocker: MockerFixture) -> None:
    rescan = mocker.spy(_native, 'rescan_fff_index')
    update = mocker.spy(_native, 'update_fff_paths')

    async def run() -> list[str]:
        session = _create_session(tmp_path)
        try:
            await session.fff.wait_ready(timeout_seconds=10.0)
            await session.get_extension('acme.text_writer', TextWriter).write_text('token.txt', 'needle_token\n')
            result = await session.fff.grep(FffGrepRequest(query='needle_token', mode='plain'))
        finally:
            await session.close()
        return [match.path for match in result.matches]

    assert asyncio.run(run()) == ['token.txt']
    assert update.call_args.args[1] == [('token.txt', False)]
    assert rescan.call_count == 0


def test_rust_write_lock_blocks_a_concurrent_native_write(tmp_path: Path) -> None:
    session = _create_session(tmp_path)
    held = session.get_extension('acme.text_writer', TextWriter).hold_write_lock()
    request = WorkspaceCreateRequest(path='native.txt', content='native\n')

    with ThreadPoolExecutor(max_workers=1) as executor:
        native_write = executor.submit(asyncio.run, session.files.create_file(request))
        time.sleep(0.3)
        blocked = not native_write.done() and not (tmp_path / 'native.txt').exists()
        held.release()
        native_write.result(timeout=10)

    assert blocked
    assert (tmp_path / 'native.txt').read_text() == 'native\n'
    asyncio.run(session.close())


def test_text_writer_requires_a_rooted_native_session_without_overrides(tmp_path: Path, mocker: MockerFixture) -> None:
    rootless = WorkspaceSessionBuilder().with_files_provider(mocker.Mock()).with_observation_store(mocker.Mock())
    overridden = WorkspaceSessionBuilder.create_native(root=tmp_path).with_search_provider(mocker.Mock())

    with pytest.raises(WorkspaceConfigurationError, match='Rootless workspace session has no extension workspace'):
        rootless.with_extension(TextWriter).build()
    with pytest.raises(WorkspaceConfigurationError, match='provider overrides has no extension workspace'):
        overridden.with_extension(TextWriter).build()
    with pytest.raises(WorkspaceConfigurationError, match='requires a native workspace session'):
        TextWriter(cast(WorkspaceSession, mocker.Mock()))


@pytest.mark.parametrize('capsule', [datetime.datetime_CAPI, 1])
def test_rust_extension_rejects_an_object_without_the_workspace_capsule(capsule: object) -> None:
    with pytest.raises(TypeError, match='did not return a capsule named ovid_native.workspace.v1'):
        writer_native.write_text(CapsuleOwner(capsule), 'notes.txt', 'text\n')


def test_rust_extension_reports_invalid_paths_and_closed_workspaces(tmp_path: Path) -> None:
    session = _create_session(tmp_path)
    writer = session.get_extension('acme.text_writer', TextWriter)
    workspace = session.get_extension_workspace_v1().workspace

    with pytest.raises(ValueError, match='escape'):
        asyncio.run(writer.write_text('../escape.txt', 'text\n'))
    asyncio.run(session.close())
    with pytest.raises(RuntimeError, match='workspace write_lock_acquire failed: workspace is closed'):
        writer_native.write_text(workspace, 'notes.txt', 'text\n')


def _create_session(root: Path) -> NativeWorkspaceSession:
    return WorkspaceSessionBuilder.create_native(root=root).with_extension(TextWriter).build()
