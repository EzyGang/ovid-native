import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from ovid_core.artifacts import FileArtifactStore
from ovid_core.identifiers import ConversationId, RunId
from ovid_core.models import BaseModel
from ovid_core.read import ResourceLimits, ResourceReadError, ResourceRequest
from ovid_core.runtime.context import RunContext
from ovid_core.services import AgentServices
from ovid_core.tools.base import BaseTool, ToolExecutionContext
from ovid_core.tools.models import ToolResult

from ovid_native.ast import (
    AstEditApplyTool,
    AstEditPreviewTool,
    AstRewriteApplyRequest,
    AstRewriteOperation,
    AstRewritePreviewRequest,
    AstScanOptions,
    AstSearchRequest,
)
from ovid_native.ast.tools import AstGrepTool, AstSourceToolset
from ovid_native.fff import FffCapability, FffConstraints, FffFindRequest
from ovid_native.fff.models import FffGrepToolRequest, FffMultiGrepToolRequest
from ovid_native.files import WorkspaceFileSchemeHandler
from ovid_native.files.edit_modes import EditMode
from ovid_native.search import GlobRequest, GrepToolRequest, SearchCapability, SearchScanOptions
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


def create_context(*, script_call: bool) -> ToolExecutionContext[None]:
    run = RunContext(deps=None, run_id=RunId.new(), conversation_id=ConversationId.new())
    return ToolExecutionContext(run=run, tool_call_id='call-1', script_call=script_call)


def create_workspace(tmp_path: Path) -> NativeWorkspaceSession:
    (tmp_path / 'sample.py').write_text('value = 1\nprint(value)\n')
    return NativeWorkspaceSession(root=tmp_path, edit_mode=EditMode.HASHLINE)


async def get_tools(
    capability: SearchCapability[None] | FffCapability[None], session: NativeWorkspaceSession
) -> list[BaseTool[None, Any, Any]]:
    bound = capability.bind(AgentServices((create_workspace_binding(session),)))
    run_context = cast('RunContext[None]', None)
    tools = [tool for toolset in bound.contributions.toolsets for tool in await toolset.get_tools(run_context)]
    return [*bound.contributions.tools, *tools]


async def call_script(tool: BaseTool[None, Any, Any], arguments: BaseModel) -> dict[str, Any]:
    result: ToolResult = await tool.execute(create_context(script_call=True), arguments)
    assert tool.script_result_type is not None
    tool.script_result_type.model_validate(result.content)
    assert result.metadata == {}
    return cast('dict[str, Any]', result.content)


def test_search_script_calls_return_plain_lines_and_direct_calls_keep_hashline(tmp_path: Path) -> None:
    async def run() -> None:
        session = create_workspace(tmp_path)
        glob, grep = await get_tools(SearchCapability[None](), session)
        request = GrepToolRequest(pattern='print', scan=SearchScanOptions(paths=('sample.py',)))

        direct = await grep.execute(create_context(script_call=False), request)
        searched = await call_script(grep, request)
        listed = await call_script(glob, GlobRequest(patterns=('*.py',)))
        await session.close()

        assert cast(str, direct.content).startswith('[sample.py#')
        file = searched['result']['files'][0]
        assert file['path'] == 'sample.py'
        assert file['matches'][0]['matched_lines'] == [{'line_number': 2, 'text': 'print(value)', 'truncated': False}]
        assert listed['result']['matches'][0]['path'] == 'sample.py'

    asyncio.run(run())


def test_fff_script_calls_return_structured_matches_for_workspace_and_artifacts(tmp_path: Path) -> None:
    async def run() -> None:
        store = FileArtifactStore(tmp_path / '.artifacts', keep_for=timedelta(days=7))
        session = create_workspace(tmp_path)
        await session.fff.start()
        await session.fff.wait_ready(timeout_seconds=10.0)
        glob, find, grep, multi = await get_tools(FffCapability[None](include_glob=True, artifacts=store), session)
        context = create_context(script_call=True)
        artifact = await store.write_artifact(context.run.conversation_id, 'needle\n')
        address = f'artifact://{artifact.id}'

        listed = await call_script(glob, GlobRequest(patterns=('*.py',)))
        found = await call_script(find, FffFindRequest(query='sample'))
        searched = await call_script(grep, FffGrepToolRequest(query='print(value)', mode='plain'))
        variants = await call_script(multi, FffMultiGrepToolRequest(patterns=('value = 1',)))
        saved = (
            await grep.execute(
                context, FffGrepToolRequest(query='needle', constraints=FffConstraints(include=(address,)))
            )
        ).content
        await session.close()

        assert listed['result']['matches'][0]['path'] == 'sample.py'
        assert found['result']['matches'][0]['path'] == 'sample.py'
        assert (searched['result']['matches'][0]['line_number'], searched['result']['matches'][0]['line']) == (
            2,
            'print(value)',
        )
        assert variants['result']['matches'][0]['line'] == 'value = 1'
        assert grep.script_result_type is not None
        grep.script_result_type.model_validate(saved)
        assert cast('dict[str, Any]', saved)['result']['files'][0]['matches'][0]['line_text'] == 'needle'

    asyncio.run(run())


def test_ast_script_calls_return_structured_matches_previews_and_changed_paths(tmp_path: Path) -> None:
    async def run() -> None:
        session = create_workspace(tmp_path)
        toolset = AstSourceToolset[None](
            provider=session.ast,
            state=session.edit_mode,
            observations=session.observations,
            tools={AstGrepTool: {}},
        )
        grep = (await toolset.get_tools(cast('RunContext[None]', None)))[0]
        preview_tool = AstEditPreviewTool[None](provider=session.ast)
        apply_tool = AstEditApplyTool[None](provider=session.ast)

        searched = await call_script(grep, AstSearchRequest(pattern='print($A)'))
        preview = await call_script(
            preview_tool,
            AstRewritePreviewRequest(
                operations=(AstRewriteOperation(pattern='print($A)', replacement='log($A)'),),
                scan=AstScanOptions(paths=('sample.py',)),
                language='python',
            ),
        )
        applied = await apply_tool.execute(
            create_context(script_call=True), AstRewriteApplyRequest(proposal_id=preview['preview']['proposal_id'])
        )
        await session.close()

        match = searched['result']['matches'][0]
        assert (match['path'], match['range']['start']['line'], match['text']) == ('sample.py', 2, 'print(value)')
        assert match['source_lines'] == [{'line_number': 2, 'text': 'print(value)'}]
        assert preview['preview']['changes'][0]['after'] == 'log(value)'
        assert apply_tool.script_result_type is not None
        apply_tool.script_result_type.model_validate(applied.content)
        assert applied.metadata == {'changed_paths': ['sample.py']}

    asyncio.run(run())


def test_script_file_read_returns_plain_text_window_and_fails_clearly(tmp_path: Path) -> None:
    async def run() -> None:
        session = create_workspace(tmp_path)
        (tmp_path / 'empty.txt').write_text('')
        handler = WorkspaceFileSchemeHandler(provider=session.files, state=session.edit_mode)
        context = create_context(script_call=True)
        limits = ResourceLimits()

        first = await handler.resolve('sample.py', ResourceRequest(), ResourceLimits(output_chars=15), context)
        whole = await handler.resolve('sample.py:2', ResourceRequest(), limits, context)
        empty = await handler.resolve('empty.txt', ResourceRequest(), limits, context)
        with pytest.raises(ResourceReadError) as missing:
            await handler.resolve('missing.py', ResourceRequest(), limits, context)
        with pytest.raises(ResourceReadError) as invalid:
            await handler.resolve('sample.py:2', ResourceRequest(offset=1), limits, context)
        await session.close()

        assert (first.text, first.offset, first.total, first.truncated) == ('value = 1', 1, 2, True)
        assert (whole.text, whole.offset, whole.total, whole.truncated) == ('print(value)', 2, 2, False)
        assert (empty.text, empty.offset, empty.total) == ('', 1, 0)
        assert (missing.value.kind, invalid.value.kind) == ('not_found', 'unsupported')

    asyncio.run(run())
