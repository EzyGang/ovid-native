import asyncio
import importlib
import inspect
import pkgutil
from dataclasses import fields
from pathlib import Path
from typing import Any, cast

from ovid_core.adapters.pydantic_ai import resolve_effect
from ovid_core.agents import AgentDefinition, AgentFactory
from ovid_core.capabilities.base import BaseCapability
from ovid_core.config.models import ModelConfig, OvidConfig
from ovid_core.read import ReadCapability
from ovid_core.routing.factory import ModelFactory
from ovid_core.routing.models import ModelCapabilities, ModelHandle, ModelRef
from ovid_core.services import AgentServices
from ovid_core.tools import ToolEffect
from ovid_core.tools.base import BaseTool, BaseToolset
from pydantic_ai import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pytest_mock import MockerFixture

import ovid_native
from ovid_native.files import WorkspaceFilesCapability
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


READ_SAFE = ToolEffect(kind='read', replay='safe')
WRITE_UNSAFE = ToolEffect(kind='workspace_write', replay='unsafe')
COMMAND_UNSAFE = ToolEffect(kind='external', replay='unsafe')


def collect_native_subclasses[T](base: type[T]) -> set[type[T]]:
    found: set[type[T]] = set()
    for subclass in base.__subclasses__():
        found |= collect_native_subclasses(subclass)
        if subclass.__module__.startswith('ovid_native.') and not inspect.isabstract(subclass):
            found.add(subclass)

    return found


def test_every_concrete_native_tool_declares_its_effect_and_namespaced_ids() -> None:
    for module in pkgutil.walk_packages(ovid_native.__path__, 'ovid_native.'):
        importlib.import_module(module.name)

    tools = {(tool.id, tool.__name__, tool.effect) for tool in collect_native_subclasses(BaseTool)}
    toolsets = {toolset.id for toolset in collect_native_subclasses(BaseToolset) if 'id' in vars(toolset)}
    capabilities = {
        field.default
        for capability in collect_native_subclasses(BaseCapability)
        for field in fields(cast('Any', capability))
        if field.name == 'id'
    }

    assert tools == {
        ('ovid_native.search.glob', 'GlobTool', READ_SAFE),
        ('ovid_native.search.grep', 'GrepTool', READ_SAFE),
        ('ovid_native.fff.glob', 'FffGlobTool', READ_SAFE),
        ('ovid_native.fff.find_files', 'FffFindTool', READ_SAFE),
        ('ovid_native.fff.grep', 'FffGrepTool', READ_SAFE),
        ('ovid_native.fff.multi_grep', 'FffMultiGrepTool', READ_SAFE),
        ('ovid_native.ast.grep', 'AstGrepTool', READ_SAFE),
        ('ovid_native.ast.edit_preview', 'AstEditPreviewTool', READ_SAFE),
        ('ovid_native.files.write', 'WriteTool', WRITE_UNSAFE),
        ('ovid_native.files.edit.replace', 'ReplaceEditTool', WRITE_UNSAFE),
        ('ovid_native.files.edit.patch', 'PatchEditTool', WRITE_UNSAFE),
        ('ovid_native.files.edit.apply_patch', 'ApplyPatchEditTool', WRITE_UNSAFE),
        ('ovid_native.files.edit.hashline', 'HashlineEditTool', WRITE_UNSAFE),
        ('ovid_native.ast.edit_apply', 'AstEditApplyTool', WRITE_UNSAFE),
        ('ovid_native.images.view', 'ViewImageTool', READ_SAFE),
        ('ovid_native.shell.run', 'ShellTool', COMMAND_UNSAFE),
        ('ovid_native.shell_jobs.start', 'ShellStartTool', COMMAND_UNSAFE),
        ('ovid_native.shell_jobs.status', 'ShellStatusTool', READ_SAFE),
        ('ovid_native.shell_jobs.output', 'ShellOutputTool', READ_SAFE),
        ('ovid_native.shell_jobs.cancel', 'ShellCancelTool', ToolEffect(kind='external', replay='safe')),
    }
    assert toolsets == {
        'ovid_native.files.edit_mode',
        'ovid_native.search.source',
        'ovid_native.fff.source',
        'ovid_native.ast.source',
    }
    assert capabilities == {
        'ovid_native.files',
        'ovid_native.file_reads',
        'ovid_native.search',
        'ovid_native.fff',
        'ovid_native.ast',
        'ovid_native.images',
        'ovid_native.shell',
        'ovid_native.shell_jobs',
    }


def test_real_agent_tool_definitions_resolve_native_effects(tmp_path: Path, mocker: MockerFixture) -> None:
    workspace = NativeWorkspaceSession(root=tmp_path)
    effects: dict[str, ToolEffect] = {}

    def build_model_response(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del messages
        effects.update((tool.name, resolve_effect(tool)) for tool in info.function_tools)
        return ModelResponse(parts=[TextPart('resolved')])

    handle = ModelHandle(
        model_id='test',
        model_name='function',
        capabilities=ModelCapabilities(
            tools=True,
            json_schema_output=True,
            json_object_output=True,
            image_output=False,
            thinking=False,
        ),
        runtime=FunctionModel(build_model_response),
    )
    model_factory = mocker.Mock()
    model_factory.build = mocker.AsyncMock(return_value=handle)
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
        result = await agent.run('Report the tool effects.', deps=None)
        return result.output

    assert asyncio.run(run()) == 'resolved'
    assert effects['read'] == READ_SAFE
    assert effects['write'] == WRITE_UNSAFE
    asyncio.run(workspace.close())
