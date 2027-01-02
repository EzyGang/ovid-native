from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from ovid_native import _native
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.errors import WorkspaceClosedError, WorkspaceConfigurationError, WorkspacePathError
from ovid_native.workspace.events import WorkspaceChangeEvent
from ovid_native.workspace.service import NativeWorkspaceSession


async def test_extension_workspace_shares_the_handle_and_publishes_session_change_events(tmp_path: Path) -> None:
    async with NativeWorkspaceSession(root=tmp_path) as session:
        events: list[WorkspaceChangeEvent] = []
        session.change_events.subscribe(events.append)

        extension = session.get_extension_workspace_v1()
        extension.changes.publish(path='src/a.py', operation='move', destination='src/b.py', generation=2, revision=3)
        extension.changes.publish(path='.', operation='invalidate', generation=1, revision=3)

        assert 'ovid_native.workspace.v1' in repr(extension.workspace.__ovid_capsule__())
        assert _native.get_workspace_revision(extension.workspace) == 1
        assert [(event.path, event.operation, event.destination, event.revision) for event in events] == [
            ('src/a.py', 'move', 'src/b.py', 3),
            ('.', 'invalidate', None, 3),
        ]
        assert {event.session_id for event in events} == {session.id}


@pytest.mark.parametrize(
    ('path', 'destination'),
    [
        ('/abs.txt', None),
        ('../escape.txt', None),
        ('src/../escape.txt', None),
        ('src//a.txt', None),
        ('src\\a.txt', None),
        ('src/', None),
        ('', None),
        ('src/a.txt', '../escape.txt'),
    ],
)
async def test_change_publisher_rejects_paths_that_are_not_normalized_and_relative(
    tmp_path: Path, path: str, destination: str | None
) -> None:
    async with NativeWorkspaceSession(root=tmp_path) as session:
        events: list[WorkspaceChangeEvent] = []
        session.change_events.subscribe(events.append)

        with pytest.raises(WorkspacePathError, match='normalized relative path'):
            session.get_extension_workspace_v1().changes.publish(
                path=path, operation='move', destination=destination, generation=1, revision=1
            )

        assert events == []


async def test_extension_workspace_refuses_rootless_overridden_and_closed_sessions(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    rootless_builder = WorkspaceSessionBuilder().with_files_provider(mocker.Mock())
    rootless = rootless_builder.with_observation_store(mocker.Mock()).build()
    overridden = WorkspaceSessionBuilder.create_native(root=tmp_path).with_search_provider(mocker.Mock()).build()
    closed = NativeWorkspaceSession(root=tmp_path)
    await closed.close()

    with pytest.raises(WorkspaceConfigurationError, match='Rootless workspace session has no extension workspace'):
        rootless.get_extension_workspace_v1()
    with pytest.raises(WorkspaceConfigurationError, match='provider overrides has no extension workspace'):
        overridden.get_extension_workspace_v1()
    with pytest.raises(WorkspaceClosedError):
        closed.get_extension_workspace_v1()
    await rootless.close()
    await overridden.close()
