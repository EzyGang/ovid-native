import asyncio
import shlex
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from ovid_core.artifacts import Artifact, FileArtifactStore
from ovid_core.identifiers import ConversationId, RunId
from ovid_core.runtime.context import RunContext
from ovid_core.services import AgentServices
from ovid_core.tools.base import BaseTool, ToolExecutionContext

from ovid_native.command.models import WorkspaceCommandRequest
from ovid_native.fff import FffCapability, FffConstraints
from ovid_native.fff.models import FffGrepToolRequest, FffMultiGrepToolRequest
from ovid_native.files.edit_modes import EditMode
from ovid_native.search import GrepToolRequest, SearchCapability, SearchScanOptions
from ovid_native.search.errors import SearchPathError
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


_SCRIPT = "import sys; sys.stdout.buffer.write(b''.join(b'line %07d\\n' % index for index in range(403_300)))"


def test_grep_tools_find_the_middle_line_of_a_command_artifact(tmp_path: Path) -> None:
    async def run() -> None:
        store, context = _create_store(tmp_path)
        session = NativeWorkspaceSession(root=_create_workspace(tmp_path))
        artifact = await store.create_artifact(context.run.conversation_id)
        output = await session.command.execute(
            WorkspaceCommandRequest(
                command=f'{shlex.quote(sys.executable)} -c {shlex.quote(_SCRIPT)}',
                max_output_bytes=24_576,
                max_head_bytes=8_192,
                artifact_path=str(artifact.path),
            )
        )
        (grep,) = await _get_source_tools(SearchCapability[None](artifacts=store), session)
        fff_grep, fff_multi = await _get_source_tools(
            FffCapability[None](include_find_files=False, artifacts=store), session
        )

        searched = await grep.execute(context, _build_grep_arguments('line 0201650', artifact.address))
        fff_searched = await fff_grep.execute(context, _build_fff_arguments('line 0201650', artifact.address))
        fff_multi_searched = await fff_multi.execute(
            context,
            FffMultiGrepToolRequest(
                patterns=('absent+text', 'line 0201651'), constraints=FffConstraints(include=(artifact.address,))
            ),
        )
        session.edit_mode.set(EditMode.HASHLINE)
        (hashline_grep,) = await _get_source_tools(SearchCapability[None](artifacts=store), session)
        hashline = await hashline_grep.execute(context, _build_grep_arguments('line 0201650', artifact.address))
        await session.close()

        assert output.artifact_bytes > 5 * 1024 * 1024
        for result, line in ((searched, 201_651), (fff_searched, 201_651), (fff_multi_searched, 201_652)):
            (file,) = result.content['result']['files']
            assert file['path'] == artifact.address
            assert file['matches'][0]['range']['start']['line'] == line
            assert file['coverage']['complete']
        assert cast(str, hashline.content).startswith(f'[{artifact.address}]\n201651:line 0201650')

    asyncio.run(run())


def test_grep_tools_reject_unknown_foreign_and_mixed_artifact_entries(tmp_path: Path) -> None:
    async def run() -> None:
        store, context = _create_store(tmp_path)
        session = NativeWorkspaceSession(root=_create_workspace(tmp_path))
        foreign = await _write_artifact(store, ConversationId.new())
        own = await _write_artifact(store, context.run.conversation_id)
        (grep,) = await _get_source_tools(SearchCapability[None](artifacts=store), session)
        fff_grep, fff_multi = await _get_source_tools(
            FffCapability[None](include_find_files=False, artifacts=store), session
        )

        with pytest.raises(SearchPathError, match='^No artifact artifact://0000000000000000 in this conversation'):
            await grep.execute(context, _build_grep_arguments('needle', 'artifact://0000000000000000'))
        with pytest.raises(SearchPathError, match=f'^No artifact {foreign.address} in this conversation'):
            await fff_grep.execute(context, _build_fff_arguments('needle', foreign.address))
        with pytest.raises(SearchPathError, match=f'^Search {own.address} without the workspace paths or globs src'):
            await fff_multi.execute(
                context,
                FffMultiGrepToolRequest(patterns=('needle',), constraints=FffConstraints(include=('src', own.address))),
            )
        await session.close()

    asyncio.run(run())


def test_grep_tools_without_artifacts_keep_their_workspace_behavior(tmp_path: Path) -> None:
    async def run() -> None:
        store, context = _create_store(tmp_path)
        session = NativeWorkspaceSession(root=_create_workspace(tmp_path))
        artifact = await _write_artifact(store, context.run.conversation_id)
        (grep,) = await _get_source_tools(SearchCapability[None](), session)
        (fff_grep,) = await _get_source_tools(
            FffCapability[None](include_find_files=False, include_multi_grep=False), session
        )
        (custom,) = await _get_source_tools(
            SearchCapability[None](artifacts=store, descriptions={'grep': 'Search text.'}), session
        )

        searched = await grep.execute(context, _build_grep_arguments('needle', 'src'))
        fff_searched = await fff_grep.execute(context, _build_fff_arguments('needle', 'src'))
        unread = await fff_grep.execute(context, _build_fff_arguments('needle', artifact.address))
        await session.close()

        assert searched.content['result']['files'][0]['path'] == 'src/sample.txt'
        assert [match['path'] for match in fff_searched.content['result']['matches']] == ['src/sample.txt']
        assert unread.content['result']['matches'] == []
        assert 'artifact://' not in f'{grep.description} {fff_grep.description}'
        assert custom.description == 'Search text.'

    asyncio.run(run())


def test_grep_tools_describe_artifact_addresses_when_artifacts_are_set(tmp_path: Path) -> None:
    async def run() -> None:
        store, _ = _create_store(tmp_path)
        session = NativeWorkspaceSession(root=_create_workspace(tmp_path))
        tools = (
            *await _get_source_tools(SearchCapability[None](artifacts=store), session),
            *await _get_source_tools(FffCapability[None](include_find_files=False, artifacts=store), session),
        )
        await session.close()

        assert [tool.description.count('`artifact://<id>`') for tool in tools] == [1, 1, 1]
        assert 'scan.paths' in tools[0].description
        assert all('constraints.include' in tool.description for tool in tools[1:])

    asyncio.run(run())


def _create_store(tmp_path: Path) -> tuple[FileArtifactStore, ToolExecutionContext[None]]:
    run = RunContext(deps=None, run_id=RunId.new(), conversation_id=ConversationId.new())
    return FileArtifactStore(tmp_path / 'artifacts', keep_for=timedelta(days=7)), ToolExecutionContext(
        run=run, tool_call_id='call'
    )


def _create_workspace(tmp_path: Path) -> Path:
    root = tmp_path / 'workspace'
    (root / 'src').mkdir(parents=True)
    (root / 'src' / 'sample.txt').write_text('needle\n')
    return root


async def _write_artifact(store: FileArtifactStore, conversation_id: ConversationId) -> Artifact:
    return await store.write_artifact(conversation_id, 'needle\n')


async def _get_source_tools(
    capability: WorkspaceToolCapability[None], session: NativeWorkspaceSession
) -> list[BaseTool[None, Any, Any]]:
    bound = capability.bind(AgentServices((create_workspace_binding(session),)))
    toolset = bound.contributions.toolsets[0]
    return list(await toolset.get_tools(cast('RunContext[None]', None)))


def _build_grep_arguments(pattern: str, path: str) -> GrepToolRequest:
    return GrepToolRequest(pattern=pattern, scan=SearchScanOptions(paths=(path,)))


def _build_fff_arguments(query: str, include: str) -> FffGrepToolRequest:
    return FffGrepToolRequest(query=query, mode='plain', constraints=FffConstraints(include=(include,)))
