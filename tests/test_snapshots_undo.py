import asyncio
from pathlib import Path

import pytest
from ovid_core.errors import AgentRunError
from ovid_core.hooks import ToolCall
from ovid_core.hooks.models import ToolCallSource
from ovid_core.messages import AgentMessage, UserPromptPart
from ovid_core.persistence import InMemoryConversationStore
from ovid_core.runtime import ConversationId, RunContext, RunId
from ovid_core.services import AgentServices
from ovid_core.sessions import RunEnd, SessionContext, SessionHookRunner
from ovid_core.tools import ToolEffect, ToolExecutionContext
from pytest_mock import MockerFixture

from ovid_native.snapshots.errors import SnapshotError
from ovid_native.snapshots.git import GitSnapshotStore
from ovid_native.snapshots.hook import SnapshotHook, can_change_files
from ovid_native.snapshots.models import RunSnapshot
from ovid_native.snapshots.undo import UndoPlan, build_undo_command, plan_undo, undo_last_turn


def create_call(source: ToolCallSource = 'ovid', name: str = 'write', effect: ToolEffect | None = None) -> ToolCall:
    return ToolCall(tool_name=name, tool_call_id='call', arguments={}, source=source, effect=effect or ToolEffect())


@pytest.mark.parametrize(
    ('call', 'expected'),
    [
        (create_call(), True),
        (create_call(effect=ToolEffect(kind='read', replay='unsafe')), False),
        (create_call(effect=ToolEffect(kind='workspace_write', replay='safe')), False),
        (create_call('mcp', effect=ToolEffect(kind='read', replay='safe')), True),
        (create_call('external', 'run_code'), False),
        (create_call('mcp', 'run_code'), True),
    ],
)
def test_unsafe_calls_and_mcp_calls_can_change_files(call: ToolCall, expected: bool) -> None:
    assert can_change_files(call) is expected


async def call_tool(hook: SnapshotHook[None], conversation_id: ConversationId, run_id: RunId, call: ToolCall) -> None:
    run = RunContext(deps=None, run_id=run_id, conversation_id=conversation_id)
    await hook.handle_tool_start(ToolExecutionContext(run=run, tool_call_id='call'), call)


async def end_run(hook: SnapshotHook[None], conversation_id: ConversationId, run_id: RunId) -> None:
    context = SessionContext(agent_id='coding', conversation_id=conversation_id, messages=(), services=AgentServices())
    await hook.handle_run_end(context, RunEnd(run_id=run_id, outcome='failed'))


class MemoryRecords(InMemoryConversationStore):
    def __init__(self) -> None:
        super().__init__()
        self.snapshots: list[RunSnapshot] = []

    async def record_snapshot(self, snapshot: RunSnapshot) -> None:
        self.snapshots.append(snapshot)

    async def load_snapshots(self, conversation_id: ConversationId) -> list[RunSnapshot]:
        return [snapshot for snapshot in self.snapshots if snapshot.conversation_id == conversation_id]

    async def remove_snapshots(self, run_id: RunId) -> None:
        self.snapshots = [snapshot for snapshot in self.snapshots if snapshot.run_id != run_id]


def test_undo_restores_all_runs_of_the_last_changed_turn_and_refuses_conflicts_and_unfinished_runs(
    tmp_path: Path,
) -> None:
    note, plan = tmp_path / 'project' / 'note.txt', tmp_path / 'project' / 'plan.txt'
    note.parent.mkdir()
    note.write_text('one\n')
    records = MemoryRecords()
    hook = SnapshotHook[None](
        store=GitSnapshotStore(tmp_path / 'store'), root=note.parent, record=records.record_snapshot
    )
    conversation_id = ConversationId.new()
    older, prompted, approved, unchanged = (RunId.new() for _ in range(4))

    async def start_run(run_id: RunId, *parts: UserPromptPart) -> None:
        await records.append(conversation_id, (AgentMessage(role='request', parts=parts, run_id=run_id),))
        await call_tool(hook, conversation_id, run_id, create_call())

    async def run() -> None:
        await start_run(older, UserPromptPart(content='Start.'))
        note.write_text('two\n')
        await end_run(hook, conversation_id, older)
        await start_run(prompted, UserPromptPart(content='Change.'))
        note.write_text('three\n')
        await end_run(hook, conversation_id, prompted)
        await start_run(approved)
        plan.write_text('new\n')
        with pytest.raises(AgentRunError, match='The last run did not end yet'):
            await undo_last_turn(hook, records, conversation_id)
        await end_run(hook, conversation_id, approved)
        await start_run(unchanged, UserPromptPart(content='Look.'))
        await end_run(hook, conversation_id, unchanged)

        assert await undo_last_turn(hook, records, ConversationId.new()) == UndoPlan()
        note.write_text('by the user\n')
        refused = await undo_last_turn(hook, records, conversation_id)
        assert (refused.conflicts, note.read_text()) == (('note.txt',), 'by the user\n')

        note.write_text('three\n')
        undone = await undo_last_turn(hook, records, conversation_id)
        assert (undone.paths, undone.conflicts) == (('note.txt', 'plan.txt'), ())
        assert (note.read_text(), plan.exists()) == ('two\n', False)
        assert {snapshot.run_id for snapshot in records.snapshots} == {older}

    asyncio.run(run())


def test_a_cancelled_undo_restores_the_files_and_forgets_the_turn(tmp_path: Path, mocker: MockerFixture) -> None:
    note = tmp_path / 'project' / 'note.txt'
    note.parent.mkdir()
    note.write_text('one\n')
    records = MemoryRecords()
    store = GitSnapshotStore(tmp_path / 'store')
    hook = SnapshotHook[None](store=store, root=note.parent, record=records.record_snapshot)
    conversation_id, run_id = ConversationId.new(), RunId.new()

    async def run() -> None:
        await call_tool(hook, conversation_id, run_id, create_call())
        note.write_text('two\n')
        await end_run(hook, conversation_id, run_id)
        restoring, restore = asyncio.Event(), store.restore

        async def restore_slowly(root: Path, snapshot_id: str, paths: tuple[str, ...]) -> tuple[str, ...]:
            skipped = await restore(root, snapshot_id, paths)
            restoring.set()
            await asyncio.sleep(0.05)
            return skipped

        mocker.patch.object(store, 'restore', restore_slowly)
        undo = asyncio.create_task(undo_last_turn(hook, records, conversation_id))
        await restoring.wait()
        undo.cancel()
        with pytest.raises(asyncio.CancelledError):
            await undo

    asyncio.run(run())

    assert (note.read_text(), records.snapshots) == ('one\n', [])


def test_the_undo_command_gives_the_reason_of_a_failed_snapshot(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / 'project').mkdir()
    records = MemoryRecords()
    store = GitSnapshotStore(tmp_path / 'store')
    hook = SnapshotHook[None](store=store, root=tmp_path / 'project', record=records.record_snapshot)
    conversation_id, run_id = ConversationId.new(), RunId.new()
    command = build_undo_command(hook, records)

    async def run() -> None:
        await call_tool(hook, conversation_id, run_id, create_call())
        await end_run(hook, conversation_id, run_id)
        mocker.patch.object(store, 'diff', side_effect=SnapshotError('The disk is full'))
        with pytest.raises(AgentRunError, match='The disk is full'):
            await command.handler(mocker.Mock(), mocker.Mock(), {'conversation_id': str(conversation_id)})

    asyncio.run(run())


def test_a_change_of_the_user_between_two_runs_is_a_conflict_only_for_a_file_of_the_runs(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    project.mkdir()
    files = [project / name for name in ('both.txt', 'early.txt', 'late.txt', 'user.txt')]
    both, early, late, user = files
    for file in files:
        file.write_text('one\n')
    records = MemoryRecords()
    hook = SnapshotHook[None](store=GitSnapshotStore(tmp_path / 'store'), root=project, record=records.record_snapshot)
    conversation_id, first, second = ConversationId.new(), RunId.new(), RunId.new()

    async def run() -> UndoPlan:
        for run_id, by_user, by_agent in ((first, (), (both, early)), (second, (early, late, user), (both, late))):
            for file in by_user:
                file.write_text('user\n')
            await call_tool(hook, conversation_id, run_id, create_call())
            for file in by_agent:
                file.write_text(f'{run_id}\n')
            await end_run(hook, conversation_id, run_id)
        return await plan_undo(hook.store, root=project, snapshots=records.snapshots)

    plan = asyncio.run(run())

    assert plan.paths == ('both.txt', 'early.txt', 'late.txt')
    assert plan.conflicts == ('early.txt', 'late.txt')


def test_hook_records_each_changing_run_once_and_the_plan_undoes_the_runs(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'a.txt').write_text('one\n')
    (project / 'user.txt').write_text('one\n')
    store = GitSnapshotStore(tmp_path / 'store')
    recorded: list[RunSnapshot] = []

    async def record(snapshot: RunSnapshot) -> None:
        recorded.append(snapshot)

    async def run() -> None:
        hook = SnapshotHook[None](store=store, root=project, record=record)
        conversation_id, first, reading, second = ConversationId.new(), RunId.new(), RunId.new(), RunId.new()
        await call_tool(hook, conversation_id, first, create_call())
        (project / 'a.txt').write_text('two\n')
        await call_tool(hook, conversation_id, first, create_call())
        await end_run(hook, conversation_id, first)
        await call_tool(hook, conversation_id, reading, create_call(effect=ToolEffect(kind='read', replay='safe')))
        await end_run(hook, conversation_id, reading)
        (project / 'user.txt').write_text('two\n')
        await call_tool(hook, conversation_id, second, create_call())
        (project / 'b.txt').write_text('new\n')
        await end_run(hook, conversation_id, second)
        assert [(item.conversation_id, item.run_id, item.stage) for item in recorded] == [
            (conversation_id, first, 'before'),
            (conversation_id, first, 'after'),
            (conversation_id, second, 'before'),
            (conversation_id, second, 'after'),
        ]

        ids = [item.snapshot_id for item in recorded]
        (project / 'user.txt').write_text('three\n')
        plan = await plan_undo(store, root=project, snapshots=recorded)
        assert plan == UndoPlan(snapshot_id=ids[0], paths=('a.txt', 'b.txt'))

        (project / 'b.txt').write_text('user\n')
        plan = await plan_undo(store, root=project, snapshots=recorded)
        assert plan == UndoPlan(snapshot_id=ids[0], paths=('a.txt', 'b.txt'), conflicts=('b.txt',))
        assert await plan_undo(store, root=project, snapshots=recorded[2:3]) == UndoPlan(
            snapshot_id=ids[2], paths=('b.txt', 'user.txt')
        )
        later = recorded[3].model_copy(update={'run_id': first})
        plan = await plan_undo(store, root=project, snapshots=(*recorded[:2], later))
        assert (plan.snapshot_id, plan.paths) == (ids[0], ('a.txt', 'b.txt', 'user.txt'))
        assert await plan_undo(store, root=project, snapshots=()) == UndoPlan()

    asyncio.run(run())


def test_run_end_waits_for_a_slow_snapshot_and_the_run_stays_unfinished(tmp_path: Path, mocker: MockerFixture) -> None:
    waiting, release = asyncio.Event(), asyncio.Event()

    async def take_slowly(root: Path) -> str:
        del root
        waiting.set()
        await release.wait()
        return 'after'

    store = mocker.Mock(snapshot=mocker.AsyncMock(return_value='before'))
    record = mocker.AsyncMock()
    hook = SnapshotHook[None](store=store, root=tmp_path, record=record)
    runner = SessionHookRunner((hook,), timeout_seconds=0.01)
    conversation_id, run_id = ConversationId.new(), RunId.new()
    context = SessionContext(agent_id='coding', conversation_id=conversation_id, messages=(), services=AgentServices())

    async def run() -> None:
        assert not hook.has_unfinished_run(conversation_id)
        await call_tool(hook, conversation_id, run_id, create_call())
        assert hook.has_unfinished_run(conversation_id)

        store.snapshot = take_slowly
        end = asyncio.create_task(runner.handle_run_end(context, RunEnd(run_id=run_id, outcome='completed')))
        await waiting.wait()
        await asyncio.sleep(0.05)
        assert hook.has_unfinished_run(conversation_id)
        release.set()
        await end
        assert not hook.has_unfinished_run(conversation_id)

    asyncio.run(run())

    assert [call.args[0].snapshot_id for call in record.await_args_list] == ['before', 'after']


def test_hook_records_nothing_without_git(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.patch('ovid_native.snapshots.git.find_program', return_value=None)
    record = mocker.AsyncMock()
    hook = SnapshotHook[None](store=GitSnapshotStore(tmp_path / 'store'), root=tmp_path, record=record)

    async def run() -> None:
        conversation_id, run_id = ConversationId.new(), RunId.new()
        await call_tool(hook, conversation_id, run_id, create_call())
        await end_run(hook, conversation_id, run_id)

    asyncio.run(run())

    record.assert_not_awaited()
    assert not (tmp_path / 'store').exists()
