from pathlib import Path

from shell_support import run_in_workspace

from ovid_native.files.models import WorkspaceMoveRequest, WorkspaceWriteRequest
from ovid_native.workspace.events import WorkspaceChangeEvent
from ovid_native.workspace.service import NativeWorkspaceSession


def list_facts(events: list[WorkspaceChangeEvent]) -> list[tuple[str, str, str | None, int]]:
    return [(event.path, event.operation, event.destination, event.revision) for event in events]


def test_a_session_reports_the_changes_of_another_session_until_it_closes(tmp_path: Path) -> None:
    same, inner = tmp_path / 'project', tmp_path / 'project' / 'inner'
    inner.mkdir(parents=True)
    events: list[WorkspaceChangeEvent] = []

    async def scenario(source: NativeWorkspaceSession) -> None:
        other = NativeWorkspaceSession(root=inner)
        follower = NativeWorkspaceSession(root=same)
        follower.change_events.subscribe(events.append)
        for session in (source, source, other, follower):
            follower.follow_changes(session)

        await source.files.write_file(WorkspaceWriteRequest(path='a.txt', content='a\n'))
        await source.files.move_file(WorkspaceMoveRequest(path='a.txt', destination='b.txt'))
        await other.files.write_file(WorkspaceWriteRequest(path='c.txt', content='c\n'))
        await follower.files.write_file(WorkspaceWriteRequest(path='own.txt', content='d\n'))
        await follower.close()
        await source.files.write_file(WorkspaceWriteRequest(path='late.txt', content='e\n'))
        await other.close()

    run_in_workspace(same, scenario)

    # A move changes two paths, and a path of another root has another meaning here.
    assert list_facts(events) == [
        ('a.txt', 'invalidate', None, 2),
        ('.', 'invalidate', None, 3),
        ('.', 'invalidate', None, 4),
        ('own.txt', 'create', None, 5),
    ]
    assert {event.session_id for event in events} == {events[0].session_id}
