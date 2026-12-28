import asyncio
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import pytest
from ovid_core.adapters.pydantic_ai import PydanticAIToolsetAdapter
from ovid_core.agents import AgentDefinition, AgentFactory
from ovid_core.config.models import ModelConfig, OvidConfig
from ovid_core.errors import ToolExecutionError
from ovid_core.read import ReadArguments, ReadCapability, ReadTool, ResourceLimits, ResourceReadError, ResourceRouter
from ovid_core.routing.factory import ModelFactory
from ovid_core.routing.models import ModelCapabilities, ModelHandle, ModelRef
from ovid_core.services import AgentServices
from ovid_core.tools import ToolApproval
from pydantic_ai import RunContext as PydanticRunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pytest_mock import MockerFixture
from read_support import CoreRead
from shell_support import build_context

from ovid_native.files import (
    EditMode,
    EditModeToolset,
    ReadLineRange,
    WorkspaceFileReadRequest,
    WorkspaceFileReadsCapability,
    WorkspaceFilesCapability,
)
from ovid_native.workspace.access import is_outside_path
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


def create_model_handle(model: FunctionModel) -> ModelHandle:
    return ModelHandle(
        model_id='test',
        model_name='function',
        capabilities=ModelCapabilities(
            tools=True,
            json_schema_output=True,
            json_object_output=True,
            image_output=False,
            thinking=False,
        ),
        runtime=model,
    )


def create_upstream_context() -> PydanticRunContext[None]:
    return PydanticRunContext(
        deps=None,
        model=TestModel(),
        usage=RunUsage(),
        tool_call_id='call-1',
        tool_name='apply_patch',
        tool_call_approved=True,
        tool_call_metadata={'approved_by': 'test'},
        run_id=str(uuid4()),
        conversation_id=str(uuid4()),
    )


def test_capability_binds_only_to_complete_workspace_and_requires_approval(tmp_path: Path) -> None:
    workspace = NativeWorkspaceSession(root=tmp_path)
    capability = WorkspaceFilesCapability[None]()
    assert capability.contributions.tools == ()
    assert capability.contributions.toolsets == ()

    bound = capability.bind(AgentServices((create_workspace_binding(workspace),)))

    assert bound.contributions.instructions
    assert [tool.id for tool in bound.contributions.tools] == ['ovid_native.files.write']
    assert bound.contributions.tools[0].approval == ToolApproval(
        required=True, reason='Create or replace a workspace file'
    )
    assert bound.build_descriptor(source='caller').resource_schemes == ('file',)
    assert len(bound.contributions.toolsets) == 1
    descriptor = bound.contributions.toolsets[0].build_descriptor(source='ovid_native.files')
    assert (descriptor.id, descriptor.approval) == (
        'ovid_native.files.edit_mode',
        ToolApproval(required=True, reason='Modify workspace files'),
    )
    asyncio.run(workspace.close())


def test_read_only_capability_serves_files_without_a_tool_or_a_change_operation(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('one\n')
    workspace = NativeWorkspaceSession(
        root=tmp_path, enabled_operations=frozenset((WorkspaceOperation.FILES, WorkspaceOperation.OBSERVATIONS))
    )
    capability = WorkspaceFileReadsCapability[None]().bind(AgentServices((create_workspace_binding(workspace),)))
    contributions = capability.contributions

    [handler] = contributions.resource_schemes
    read = CoreRead(ReadTool[None](ResourceRouter(schemes=(handler,)), ResourceLimits()))
    content, _ = asyncio.run(read('notes.txt'))
    asyncio.run(workspace.close())

    assert content == '[notes.txt]\n1:one'
    assert (contributions.tools, contributions.toolsets) == ((), ())


def test_reads_of_the_workspace_only_open_nothing_outside_of_it(tmp_path: Path) -> None:
    root, outside = tmp_path / 'root', tmp_path / 'outside'
    for folder in (root, outside):
        folder.mkdir()
        (folder / 'notes.txt').write_text(f'{folder.name}\n')
    (root / 'link').symlink_to(outside, target_is_directory=True)

    async def run() -> None:
        async with NativeWorkspaceSession(root=root) as workspace:
            services = AgentServices((create_workspace_binding(workspace),))
            capability = WorkspaceFileReadsCapability[None](only_workspace=True).bind(services)
            [handler] = capability.contributions.resource_schemes
            read = CoreRead(ReadTool[None](ResourceRouter(schemes=(handler,)), ResourceLimits()))

            for path in ('notes.txt', f'{root.resolve().as_posix()}/notes.txt'):
                assert (await read(path))[0] == '[notes.txt]\n1:root'
            for path in (f'{outside}/notes.txt', str(outside), '../outside/notes.txt', 'link/notes.txt'):
                with pytest.raises(ToolExecutionError, match='Could not read'):
                    await read(path)
            mixed, _ = await read(f'notes.txt; {outside}/notes.txt')
            assert ('1:root' in mixed, '1:outside' in mixed) == (True, False)

            source = await handler.open_source(f'{outside}/notes.txt', ResourceLimits(), build_context())
            with pytest.raises(ResourceReadError, match='outside of it'):
                await source.read()
            script = build_context(script_call=True)
            with pytest.raises(ToolExecutionError, match='outside of it'):
                await read.tool.execute(script, ReadArguments(path=f'{outside}/notes.txt'))

    asyncio.run(run())


def test_a_path_is_outside_of_a_workspace_without_a_root_only_when_it_is_absolute() -> None:
    assert [is_outside_path(path, None) for path in ('notes.txt', '/notes.txt', '\\notes.txt')] == [False, True, True]


def test_bound_edit_call_keeps_captured_mode_and_policy_generation(tmp_path: Path) -> None:
    source = tmp_path / 'source.txt'
    source.write_text('one\n')
    workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=EditMode.APPLY_PATCH)
    asyncio.run(
        workspace.files.read_file(WorkspaceFileReadRequest(path='source.txt', ranges=(ReadLineRange(start=1),)))
    )
    capability = WorkspaceFilesCapability[None]().bind(AgentServices((create_workspace_binding(workspace),)))
    adapter = PydanticAIToolsetAdapter(source=capability.contributions.toolsets[0])
    context = create_upstream_context()

    first_step = asyncio.run(adapter.for_run_step(context))
    first_definitions = asyncio.run(first_step.get_tools(context))
    assert tuple(first_definitions) == ('edit',)
    assert first_definitions['edit'].tool_def.kind == 'unapproved'
    assert first_definitions['edit'].tool_def.metadata['ovid_input_format'] == 'text'
    workspace.edit_mode.set(EditMode.REPLACE)
    workspace.policy.update(max_read_bytes=1024)
    patch = '*** Begin Patch\n*** Update File: source.txt\n@@\n-one\n+two\n*** End Patch'
    first_result = asyncio.run(
        first_step.call_tool(
            'edit',
            {'input': patch},
            context,
            first_definitions['edit'],
        )
    )
    assert source.read_text() == 'two\n'
    assert first_result.metadata['mode'] == 'apply_patch'
    assert first_result.metadata['mode_generation'] == 1
    assert first_result.metadata['policy_generation'] == 1

    second_step = asyncio.run(adapter.for_run_step(context))
    second_definitions = asyncio.run(second_step.get_tools(context))
    assert tuple(second_definitions) == ('edit',)
    second_result = asyncio.run(
        second_step.call_tool(
            'edit',
            {'path': 'source.txt', 'old_string': 'two', 'new_string': 'three'},
            context,
            second_definitions['edit'],
        )
    )
    assert source.read_text() == 'three\n'
    assert second_result.metadata['mode'] == 'replace'
    assert second_result.metadata['mode_generation'] == 2
    assert second_result.metadata['policy_generation'] == 2
    asyncio.run(workspace.close())


def test_real_agent_sees_mode_schema_change_without_rebuild(tmp_path: Path, mocker: MockerFixture) -> None:
    source = tmp_path / 'source.txt'
    source.write_text('one\n')
    workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=EditMode.APPLY_PATCH)
    seen: list[tuple[str, ...]] = []

    def build_model_response(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        names = tuple(tool.name for tool in info.function_tools)
        seen.append(names)
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if not returns:
            assert 'edit' in names
            workspace.edit_mode.set(EditMode.REPLACE)
            return ModelResponse(parts=[ToolCallPart('read', {'path': 'source.txt'})])
        assert 'edit' in names
        return ModelResponse(parts=[TextPart('observed dynamic files')])

    model_factory = mocker.Mock()
    model_factory.build = mocker.AsyncMock(return_value=create_model_handle(FunctionModel(build_model_response)))
    factory = AgentFactory(
        config=OvidConfig(models={'test': ModelConfig(provider='test', model='function')}),
        model_factory=cast('ModelFactory', model_factory),
    )
    definition = AgentDefinition[None, str](
        model=ModelRef(name='test'),
        deps_type=type(None),
        output_type=str,
        capabilities=(WorkspaceFilesCapability[None](), ReadCapability[None]()),
        services=AgentServices((create_workspace_binding(workspace),)),
    )

    async def run() -> str:
        agent = await factory.build(definition)
        result = await agent.run('Read the source.', deps=None)
        assert agent.diagnostics.services[0].consumers == ('ovid_native.files',)
        return result.output

    assert asyncio.run(run()) == 'observed dynamic files'
    assert len(seen) == 2
    asyncio.run(workspace.close())


def test_real_agent_recovers_from_native_read_errors(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / 'source.txt').write_text('recovered\n')
    workspace = NativeWorkspaceSession(root=tmp_path)

    def build_model_response(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del info
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if not returns:
            return ModelResponse(parts=[ToolCallPart('read', {'path': 'missing.txt'})])
        result = returns[-1]
        if len(returns) == 1:
            assert result.outcome == 'failed'
            assert 'cannot inspect missing.txt' in result.content
            return ModelResponse(parts=[ToolCallPart('read', {'path': 'source.txt:1+x'})])
        if len(returns) == 2:
            assert result.outcome == 'failed'
            assert 'Invalid read selector' in result.content
            return ModelResponse(parts=[ToolCallPart('read', {'path': 'source.txt'})])
        assert result.outcome == 'success'
        assert result.metadata['resource']['status'] == 'ok'
        assert '1:recovered' in result.content
        return ModelResponse(parts=[TextPart('recovered after native read errors')])

    model_factory = mocker.Mock()
    model_factory.build = mocker.AsyncMock(return_value=create_model_handle(FunctionModel(build_model_response)))
    factory = AgentFactory(
        config=OvidConfig(models={'test': ModelConfig(provider='test', model='function')}),
        model_factory=cast('ModelFactory', model_factory),
    )
    definition = AgentDefinition[None, str](
        model=ModelRef(name='test'),
        deps_type=type(None),
        output_type=str,
        capabilities=(WorkspaceFilesCapability[None](), ReadCapability[None]()),
        services=AgentServices((create_workspace_binding(workspace),)),
    )

    async def run() -> str:
        agent = await factory.build(definition)
        result = await agent.run('Read the source, correcting failed read requests.', deps=None)
        return result.output

    assert asyncio.run(run()) == 'recovered after native read errors'
    asyncio.run(workspace.close())


def test_custom_edit_mode_binds_captured_selection_and_requires_approval(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    custom_tool = mocker.Mock()
    custom_tool.approval = ToolApproval(required=True, reason='Custom workspace mutation')
    provider = mocker.Mock()
    provider.id = 'example.semantic_patch'
    provider.required_operations = frozenset((WorkspaceOperation.FILES, WorkspaceOperation.OBSERVATIONS))
    provider.bind.return_value = custom_tool
    workspace = NativeWorkspaceSession(
        root=tmp_path,
        edit_mode=provider.id,
        edit_mode_providers=(provider,),
    )
    capability = WorkspaceFilesCapability[None]().bind(AgentServices((create_workspace_binding(workspace),)))
    toolset = capability.contributions.toolsets[0]
    bound = asyncio.run(toolset.prepare_for_step(cast('Any', None)))
    tools = asyncio.run(bound.get_tools(cast('Any', None)))

    assert tuple(tools) == (custom_tool,)
    provider.bind.assert_called_once_with(workspace, workspace.edit_mode.current)

    missing_provider = EditModeToolset[None](
        provider=workspace.files,
        state=workspace.edit_mode,
        workspace=workspace,
        mode_providers=(),
        tool_text={},
    )
    with pytest.raises(ValueError, match='provider is unavailable'):
        asyncio.run(missing_provider.prepare_for_step(cast('Any', None)))

    custom_tool.approval = ToolApproval()
    with pytest.raises(ValueError, match='must require approval'):
        asyncio.run(toolset.prepare_for_step(cast('Any', None)))

    asyncio.run(workspace.close())
