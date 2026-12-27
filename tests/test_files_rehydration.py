import asyncio
from hashlib import sha256
from pathlib import Path
from typing import cast

import pytest
from ovid_core.messages import AgentMessage, ToolReturnPart, UserPromptPart
from ovid_core.runtime import ConversationId, RunId
from ovid_core.runtime.context import RunContext
from ovid_core.tools.base import ToolExecutionContext
from ovid_core.tools.models import ToolResult
from pydantic import JsonValue
from pytest_mock import MockerFixture
from read_support import create_core_read

from ovid_native.ast.models import AstSearchRequest
from ovid_native.ast.tools import AstGrepTool
from ovid_native.fff.models import FffGrepToolRequest, FffMultiGrepToolRequest
from ovid_native.fff.tools import FffGrepTool, FffMultiGrepTool
from ovid_native.files.edit_tools import build_tool_edit_result
from ovid_native.files.models import HashlineEditRequest
from ovid_native.files.rehydration import build_observation_rehydration, collect_receipts_from_tool_results
from ovid_native.search.models import GrepToolRequest
from ovid_native.search.tools import GrepTool
from ovid_native.workspace.errors import WorkspaceObservationCollisionError
from ovid_native.workspace.evidence import WorkspaceSourcePresenter, capture_source_presentation
from ovid_native.workspace.models import WorkspaceSession, WorkspaceSessionId
from ovid_native.workspace.policy import WorkspacePolicy
from ovid_native.workspace.provider_observations import ProviderWorkspaceObservationService
from ovid_native.workspace.rehydration import WorkspaceRehydrationReport, WorkspaceRehydrationRequest
from ovid_native.workspace.service import NativeWorkspaceSession


_SOURCE = 'print(alpha)\n'
_DIGEST = sha256(_SOURCE.encode()).hexdigest()


def create_tool_context() -> ToolExecutionContext[None]:
    return ToolExecutionContext(run=cast('RunContext[None]', None), tool_call_id='call-1')


def get_metadata(result: ToolResult) -> JsonValue:
    return cast(JsonValue, result.metadata)


@pytest.mark.parametrize('mode', ['hashline', 'replace'])
def test_read_and_source_tools_persist_full_receipts(tmp_path: Path, mode: str) -> None:
    async def run() -> list[JsonValue]:
        (tmp_path / 'source.py').write_text(_SOURCE)
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=mode)
        selection = workspace.edit_mode.current
        presenter = WorkspaceSourcePresenter(
            observations=workspace.observations,
            presentation=capture_source_presentation(selection.mode, selection.generation),
        )
        await workspace.fff.start()
        await workspace.fff.wait_ready(timeout_seconds=10.0)
        results = [
            await create_core_read(workspace).execute_read('source.py'),
            await GrepTool[None](provider=workspace.search, presenter=presenter).execute(
                create_tool_context(), GrepToolRequest(pattern='alpha')
            ),
            await FffGrepTool[None](provider=workspace.fff, presenter=presenter).execute(
                create_tool_context(), FffGrepToolRequest(query='alpha', mode='plain')
            ),
            await FffMultiGrepTool[None](provider=workspace.fff, presenter=presenter).execute(
                create_tool_context(), FffMultiGrepToolRequest(patterns=('alpha',))
            ),
            await AstGrepTool[None](provider=workspace.ast, presenter=presenter).execute(
                create_tool_context(), AstSearchRequest(pattern='print($A)')
            ),
        ]
        await workspace.close()
        return [get_metadata(result) for result in results]

    for value in asyncio.run(run()):
        assert collect_receipts_from_tool_results([value]) == (
            WorkspaceRehydrationRequest(
                path='source.py',
                content_sha256=_DIGEST,
                visible_ranges=((1, 1),),
                complete_presentation=True,
            ),
        )


def test_edit_results_persist_post_edit_receipts(tmp_path: Path) -> None:
    async def run() -> JsonValue:
        (tmp_path / 'source.txt').write_text('one\ntwo\n')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode='hashline')
        content, read = await create_core_read(workspace)('source.txt; source.txt:1')
        header, first = content.splitlines()[:2]
        locator = first.split('|', maxsplit=1)[0]
        patch = f'*** Begin Patch\n{header}\nPUT {locator}.={locator}:\n+changed\n*** End Patch\n'
        edit = await workspace.files.apply_hashline(HashlineEditRequest(input=patch))
        await workspace.close()
        assert len(collect_receipts_from_tool_results([read])) == 2
        return get_metadata(build_tool_edit_result(edit, capture_source_presentation('hashline', 1)))

    (request,) = collect_receipts_from_tool_results([asyncio.run(run())])

    assert request.path == 'source.txt'
    assert request.content_sha256 == sha256(b'changed\ntwo\n').hexdigest()
    assert request.line_numbers == (1,)


def test_extraction_ignores_old_and_malformed_metadata() -> None:
    valid = {'path': 'a.txt', 'tag': 'ABCD', 'content_sha256': _DIGEST, 'visible_ranges': [[1, 2]]}
    values: list[JsonValue] = [
        None,
        'content',
        {'observation': 'ABCD'},
        {'observations': 'ABCD'},
        {'observations': [1, {'path': 'a.txt'}, {**valid, 'complete_presentation': False, 'visible_ranges': [[2, 1]]}]},
        {'observations': [{**valid, 'complete_presentation': True}]},
    ]

    (request,) = collect_receipts_from_tool_results(values)

    assert request.line_numbers == (1, 2)
    assert request.complete_presentation is True


def test_capability_restores_the_receipts_of_each_conversation_once_per_session(mocker: MockerFixture) -> None:
    requests = {path: _build_request(path, path) for path in ('read.py', 'envelope.py', 'edit.py')}
    stored = {path: {'observations': [request.model_dump(mode='json')]} for path, request in requests.items()}
    first, second, empty = ConversationId.new(), ConversationId.new(), ConversationId.new()
    first_history = (
        _build_history(
            ToolReturnPart(tool_name='read', content='', tool_call_id='1', metadata={'resource': stored['read.py']})
        ),
        _build_history(
            ToolReturnPart(
                tool_name='edit', content={'content': 'Edited.', 'metadata': stored['envelope.py']}, tool_call_id='2'
            )
        ),
    )
    second_history = (
        _build_history(
            ToolReturnPart(tool_name='edit', content='', tool_call_id='3', metadata=stored['edit.py']),
            ToolReturnPart(tool_name='bash', content='plain', tool_call_id='4'),
        ),
    )
    workspace = mocker.Mock()
    workspace.observations.rehydrate = mocker.AsyncMock()

    async def run() -> None:
        capability = build_observation_rehydration(cast(WorkspaceSession, workspace))
        for conversation_id, history in (
            (first, first_history),
            (first, first_history),
            (second, second_history),
            (empty, (_build_history(UserPromptPart(content='Continue.')),)),
        ):
            context = RunContext(deps=None, run_id=RunId.new(), conversation_id=conversation_id)
            assert await capability.processor(context, history) is history

    asyncio.run(run())

    assert [awaited.args for awaited in workspace.observations.rehydrate.await_args_list] == [
        ((requests['read.py'], requests['envelope.py']),),
        ((requests['edit.py'],),),
    ]


def test_provider_rehydration_verifies_digests_and_retention(tmp_path: Path, mocker: MockerFixture) -> None:
    async def run() -> tuple[WorkspaceRehydrationReport, WorkspaceRehydrationReport]:
        for index in range(257):
            (tmp_path / f'{index}.txt').write_text(f'{index}\n')
        (tmp_path / 'large.txt').write_text('x' * 128)
        workspace = NativeWorkspaceSession(root=tmp_path, policy=WorkspacePolicy(max_observation_file_bytes=64))
        service = ProviderWorkspaceObservationService(workspace.files, session_id=WorkspaceSessionId('outer'))
        requests = [_build_request(f'{index}.txt', f'{index}\n') for index in range(257)]
        stale = [
            _build_request('missing.txt', 'x'),
            _build_request('large.txt', 'x' * 128),
            _build_request('0.txt', 'changed\n'),
            _build_request('0.txt', '0\n', end=2),
        ]

        retained = await service.rehydrate([requests[256], *stale, requests[0], *requests[:256]])
        mocker.patch.object(service, '_record', side_effect=WorkspaceObservationCollisionError('ambiguous'))
        collided = await service.rehydrate([requests[0]])
        await workspace.close()
        return retained, collided

    retained, collided = asyncio.run(run())

    assert retained == WorkspaceRehydrationReport(restored=257, stale=4, skipped=1)
    assert collided == WorkspaceRehydrationReport(restored=0, stale=1, skipped=0)


def _build_history(*parts: ToolReturnPart | UserPromptPart) -> AgentMessage:
    return AgentMessage(role='request', parts=parts)


def _build_request(path: str, content: str, *, end: int = 1) -> WorkspaceRehydrationRequest:
    return WorkspaceRehydrationRequest(
        path=path,
        content_sha256=sha256(content.encode()).hexdigest(),
        visible_ranges=((1, end),),
        complete_presentation=True,
    )
