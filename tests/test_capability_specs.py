import asyncio
from pathlib import Path
from typing import Any, cast

import pytest
from ovid_core.agents import AgentDefinition, AgentFactory
from ovid_core.capabilities.base import BaseCapability
from ovid_core.config.models import CapabilitySpecConfig, ModelConfig, OvidConfig
from ovid_core.errors import ConfigurationError
from ovid_core.routing.factory import ModelFactory
from ovid_core.routing.models import ModelCapabilities, ModelHandle, ModelRef
from ovid_core.services import AgentServices
from pydantic_ai import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pytest_mock import MockerFixture

from ovid_native.ast import AstCapability
from ovid_native.fff import FffCapability
from ovid_native.files import WorkspaceFileReadsCapability, WorkspaceFilesCapability
from ovid_native.search import SearchCapability
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


NATIVE_TYPES: tuple[type[BaseCapability[Any]], ...] = (
    WorkspaceFilesCapability,
    WorkspaceFileReadsCapability,
    SearchCapability,
    FffCapability,
    AstCapability,
)


def create_agent_factory(
    mocker: MockerFixture, specs: tuple[CapabilitySpecConfig, ...], tools: list[set[str]]
) -> AgentFactory:
    def build_model_response(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del messages
        tools.append({tool.name for tool in info.function_tools})
        return ModelResponse(parts=[TextPart('done')])

    handle = ModelHandle(
        model_id='test',
        model_name='function',
        capabilities=ModelCapabilities(
            tools=True, json_schema_output=True, json_object_output=True, image_output=False, thinking=False
        ),
        runtime=FunctionModel(build_model_response),
    )
    model_factory = mocker.Mock()
    model_factory.build = mocker.AsyncMock(return_value=handle)
    return AgentFactory(
        config=OvidConfig(models={'test': ModelConfig(provider='test', model='function')}, capabilities=specs),
        model_factory=cast('ModelFactory', model_factory),
        capability_types=NATIVE_TYPES,
    )


def run_agent(agent_factory: AgentFactory, root: Path) -> tuple[tuple[str, str], ...]:
    workspace = NativeWorkspaceSession(root=root)
    definition = AgentDefinition[None, str](
        model=ModelRef(name='test'),
        deps_type=type(None),
        output_type=str,
        services=AgentServices((create_workspace_binding(workspace),)),
    )

    async def run() -> tuple[tuple[str, str], ...]:
        try:
            agent = await agent_factory.build(definition)
            await agent.run('Hello.', deps=None)
            extensions = agent.diagnostics.extensions
            return tuple((item.id, item.source) for item in extensions if item.kind == 'capability')
        finally:
            await workspace.close()

    return asyncio.run(run())


@pytest.mark.parametrize(
    'name', ['ovid_native.files', 'ovid_native.file_reads', 'ovid_native.search', 'ovid_native.fff', 'ovid_native.ast']
)
def test_configuration_builds_native_capability(tmp_path: Path, mocker: MockerFixture, name: str) -> None:
    specs = (CapabilitySpecConfig(type=name),)

    assert run_agent(create_agent_factory(mocker, specs, []), tmp_path) == ((name, 'configuration'),)


def test_configuration_applies_native_capability_arguments(tmp_path: Path, mocker: MockerFixture) -> None:
    tools: list[set[str]] = []
    specs = (
        CapabilitySpecConfig(type='ovid_native.search'),
        CapabilitySpecConfig(
            type='ovid_native.fff',
            args={'defer_loading': False, 'include_glob': True, 'wire_names': {'grep': 'fff_grep', 'glob': 'fff_glob'}},
        ),
    )

    run_agent(create_agent_factory(mocker, specs, tools), tmp_path)

    assert tools == [{'glob', 'grep', 'find_files', 'fff_glob', 'fff_grep', 'multi_grep'}]


@pytest.mark.parametrize(
    'args', [{'unknown': True}, {'wire_names': {'missing': 'name'}}, {'descriptions': {'grep': ''}}]
)
def test_configuration_rejects_invalid_native_arguments(
    tmp_path: Path, mocker: MockerFixture, args: dict[str, Any]
) -> None:
    specs = (CapabilitySpecConfig(type='ovid_native.search', args=args),)

    with pytest.raises(ConfigurationError, match="'ovid_native.search' rejected its arguments"):
        run_agent(create_agent_factory(mocker, specs, []), tmp_path)
