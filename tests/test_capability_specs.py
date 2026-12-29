from pathlib import Path
from typing import Any

import pytest
from ovid_core.agents import AgentDefinition, AgentFactory
from ovid_core.capabilities.base import BaseCapability
from ovid_core.config.models import CapabilitySpecConfig, ModelConfig, OvidConfig
from ovid_core.errors import ConfigurationError
from ovid_core.routing.models import ModelRef
from ovid_core.services import AgentServices
from ovid_core.testing import ScriptedModel
from shell_support import run_in_workspace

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


def run_configured_agent(root: Path, *specs: CapabilitySpecConfig) -> tuple[list[tuple[str, str]], frozenset[str]]:
    """Return the ID and the source of each capability of an agent, and the tools that its model sees."""
    model = ScriptedModel('done')
    factory = AgentFactory(
        config=OvidConfig(models={'test': ModelConfig(provider='test', model='scripted')}, capabilities=specs),
        model_factory=model,
        capability_types=NATIVE_TYPES,
    )

    async def scenario(workspace: NativeWorkspaceSession) -> list[tuple[str, str]]:
        definition = AgentDefinition[None, str](
            model=ModelRef(name='test'),
            deps_type=type(None),
            output_type=str,
            services=AgentServices((create_workspace_binding(workspace),)),
        )
        agent = await factory.build(definition)
        await agent.run('Hello.', deps=None)
        return [(item.id, item.source) for item in agent.diagnostics.extensions if item.kind == 'capability']

    capabilities = run_in_workspace(root, scenario)
    return capabilities, model.visible_tools[0]


@pytest.mark.parametrize(
    'name', ['ovid_native.files', 'ovid_native.file_reads', 'ovid_native.search', 'ovid_native.fff', 'ovid_native.ast']
)
def test_configuration_builds_native_capability(tmp_path: Path, name: str) -> None:
    capabilities, _ = run_configured_agent(tmp_path, CapabilitySpecConfig(type=name))

    assert capabilities == [(name, 'configuration')]


def test_configuration_applies_native_capability_arguments(tmp_path: Path) -> None:
    _, tools = run_configured_agent(
        tmp_path,
        CapabilitySpecConfig(type='ovid_native.search'),
        CapabilitySpecConfig(
            type='ovid_native.fff',
            args={'defer_loading': False, 'include_glob': True, 'wire_names': {'grep': 'fff_grep', 'glob': 'fff_glob'}},
        ),
    )

    assert tools == {'glob', 'grep', 'find_files', 'fff_glob', 'fff_grep', 'multi_grep'}


@pytest.mark.parametrize(
    'args', [{'unknown': True}, {'wire_names': {'missing': 'name'}}, {'descriptions': {'grep': ''}}]
)
def test_configuration_rejects_invalid_native_arguments(tmp_path: Path, args: dict[str, Any]) -> None:
    with pytest.raises(ConfigurationError, match="'ovid_native.search' rejected its arguments"):
        run_configured_agent(tmp_path, CapabilitySpecConfig(type='ovid_native.search', args=args))
