import asyncio
from pathlib import Path
from typing import cast

import pytest
from ovid_core.runtime.context import RunContext
from ovid_core.services import AgentServices
from ovid_core.tools.base import ToolExecutionContext
from pytest_mock import MockerFixture

from ovid_native.fff import FffByteRange, FffCapability, FffConfigurationError, FffGrepMatch, FffGrepResult
from ovid_native.fff.models import FffGrepToolRequest, FffMultiGrepToolRequest
from ovid_native.fff.tools import FffGrepTool, FffMultiGrepTool, FffSourceToolset
from ovid_native.files.edit_modes import EditMode
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


def create_tool_context() -> ToolExecutionContext[None]:
    return ToolExecutionContext(run=cast('RunContext[None]', None), tool_call_id='call-1')


def test_source_toolset_captures_plain_context_and_rejects_approximate_hashline(tmp_path: Path) -> None:
    async def run() -> None:
        (tmp_path / 'variants.txt').write_text('before\ncredential_resolver\nafter\na+b\n')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=EditMode.APPLY_PATCH)
        await workspace.fff.start()
        await workspace.fff.wait_ready(timeout_seconds=10.0)
        toolset = FffSourceToolset[None](
            provider=workspace.fff,
            state=workspace.edit_mode,
            observations=workspace.observations,
            tools={FffGrepTool: {}, FffMultiGrepTool: {}},
        )
        run_context = cast('RunContext[None]', None)
        grep, multi = await toolset.get_tools(run_context)
        plain = await grep.execute(
            create_tool_context(),
            FffGrepToolRequest(
                query='credential_resolver',
                mode='plain',
                context_before=1,
                context_after=1,
            ),
        )
        literal = await multi.execute(create_tool_context(), FffMultiGrepToolRequest(patterns=('a+b',)))
        assert plain.content['result']['matches'][0]['line'] == 'credential_resolver'
        assert literal.content['result']['matches'][0]['line'] == 'a+b'

        workspace.edit_mode.set(EditMode.HASHLINE)
        hashline_grep = (await toolset.get_tools(run_context))[0]
        approximate = await hashline_grep.execute(
            create_tool_context(),
            FffGrepToolRequest(query='credential_resolve', mode='fuzzy'),
        )
        assert '[uneditable: FFF match is approximate' in cast(str, approximate.content)
        await workspace.close()

    asyncio.run(run())


def test_hashline_grep_tags_a_match_after_multibyte_text(tmp_path: Path) -> None:
    async def run() -> None:
        (tmp_path / 'names.py').write_text('first\néé = REP\n', encoding='utf-8')
        workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=EditMode.HASHLINE)
        await workspace.fff.start()
        await workspace.fff.wait_ready(timeout_seconds=10.0)
        toolset = FffSourceToolset[None](
            provider=workspace.fff,
            state=workspace.edit_mode,
            observations=workspace.observations,
            tools={FffGrepTool: {}},
        )
        grep = (await toolset.get_tools(cast('RunContext[None]', None)))[0]

        result = await grep.execute(create_tool_context(), FffGrepToolRequest(query='REP', mode='plain'))

        assert cast(str, result.content).splitlines()[1].endswith('|éé = REP')
        await workspace.close()

    asyncio.run(run())


def test_exact_provider_match_requires_a_current_absolute_source_span(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    async def run() -> None:
        (tmp_path / 'source.txt').write_bytes(b'\xef\xbb\xbfalpha\r\nbeta\r\n')
        correct = FffGrepMatch(
            path='source.txt',
            line_number=2,
            column=2,
            byte_offset=10,
            line='beta',
            match_ranges=(FffByteRange(start=1, end=3),),
        )
        stale = correct.model_copy(update={'byte_offset': 1})
        missing = correct.model_copy(update={'match_ranges': ()})
        provider = mocker.Mock()
        provider.grep = mocker.AsyncMock(
            side_effect=(_build_fff_result(correct), _build_fff_result(stale), _build_fff_result(missing))
        )
        provider.close = mocker.AsyncMock()
        workspace = NativeWorkspaceSession(root=tmp_path, fff_provider=provider, edit_mode=EditMode.HASHLINE)
        toolset = FffSourceToolset[None](
            provider=provider,
            state=workspace.edit_mode,
            observations=workspace.observations,
            tools={FffGrepTool: {}},
        )
        grep = (await toolset.get_tools(cast('RunContext[None]', None)))[0]

        current = await grep.execute(create_tool_context(), FffGrepToolRequest(query='et'))
        wrong_offset = await grep.execute(create_tool_context(), FffGrepToolRequest(query='et'))
        no_span = await grep.execute(create_tool_context(), FffGrepToolRequest(query='et'))

        assert cast(str, current.content).splitlines()[1].endswith('|beta')
        assert '[uneditable: source evidence has an invalid UTF-8 span' in cast(str, wrong_offset.content)
        assert '[uneditable: FFF match has no exact source span' in cast(str, no_span.content)
        await workspace.close()

    asyncio.run(run())


def test_hashline_grep_content_reports_fallbacks_incomplete_indexes_and_pagination(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    async def run() -> None:
        (tmp_path / 'source.txt').write_text('beta\n')
        match = FffGrepMatch(
            path='source.txt',
            line_number=1,
            column=1,
            byte_offset=0,
            line='beta',
            match_ranges=(FffByteRange(start=0, end=4),),
        )
        page = _build_fff_result(match).model_copy(
            update={'completion': 'index_incomplete', 'index_complete': False, 'next_file_offset': 3}
        )
        fallback = page.model_copy(
            update={
                'matches': (),
                'actual_mode': 'fuzzy',
                'fallback_from': 'plain',
                'approximate': True,
                'completion': 'time_budget_reached',
                'index_complete': True,
                'next_file_offset': None,
            }
        )
        provider = mocker.Mock()
        provider.grep = mocker.AsyncMock(side_effect=(page, fallback))
        provider.close = mocker.AsyncMock()
        workspace = NativeWorkspaceSession(root=tmp_path, fff_provider=provider, edit_mode=EditMode.HASHLINE)
        toolset = FffSourceToolset[None](
            provider=provider,
            state=workspace.edit_mode,
            observations=workspace.observations,
            tools={FffGrepTool: {}},
        )
        grep = (await toolset.get_tools(cast('RunContext[None]', None)))[0]

        paged = await grep.execute(create_tool_context(), FffGrepToolRequest(query='beta'))
        fell_back = await grep.execute(create_tool_context(), FffGrepToolRequest(query='btea'))

        assert cast(str, paged.content).split('\n\n')[-1].splitlines() == [
            'Incomplete: the file index is still building, so some files were not searched.',
            'More files may match: continue with file_offset=3.',
        ]
        assert fell_back.content == (
            'No matches (1 files searched).\n'
            'No plain matches, so fuzzy matching was used.\n'
            'Incomplete: the search time budget was reached.'
        )
        await workspace.close()

    asyncio.run(run())


def _build_fff_result(match: FffGrepMatch) -> FffGrepResult:
    return FffGrepResult(
        matches=(match,),
        actual_mode='plain',
        approximate=False,
        completion='complete',
        indexed_files=1,
        searchable_files=1,
        files_searched=1,
        files_with_matches=1,
        next_file_offset=None,
        index_complete=True,
    )


def test_capability_omits_disabled_tools_and_instructions(tmp_path: Path) -> None:
    workspace = NativeWorkspaceSession(root=tmp_path)
    services = AgentServices((create_workspace_binding(workspace),))
    capability: FffCapability[None] = FffCapability(
        include_grep=False,
        include_multi_grep=False,
    ).bind(services)

    assert [tool.id for tool in capability.contributions.tools] == ['ovid_native.fff.find_files']
    instructions = capability.contributions.instructions[0]
    assert 'next_file_offset' not in instructions
    assert 'multi_grep' not in instructions
    grep_only: FffCapability[None] = FffCapability(
        include_find_files=False,
        include_multi_grep=False,
    ).bind(services)
    assert grep_only.contributions.tools == ()
    assert [toolset.id for toolset in grep_only.contributions.toolsets] == ['ovid_native.fff.source']
    run_context = cast('RunContext[None]', None)
    grep_tools = asyncio.run(grep_only.contributions.toolsets[0].get_tools(run_context))
    assert [tool.id for tool in grep_tools] == ['ovid_native.fff.grep']
    multi_only: FffCapability[None] = FffCapability(
        include_find_files=False,
        include_grep=False,
    ).bind(services)
    multi_tools = asyncio.run(multi_only.contributions.toolsets[0].get_tools(run_context))
    assert [tool.id for tool in multi_tools] == ['ovid_native.fff.multi_grep']
    assert 'find_files' not in grep_only.contributions.instructions[0]
    asyncio.run(workspace.close())


def test_capability_rejects_invalid_configuration() -> None:
    with pytest.raises(FffConfigurationError):
        FffCapability(
            include_glob=False,
            include_find_files=False,
            include_grep=False,
            include_multi_grep=False,
        )
