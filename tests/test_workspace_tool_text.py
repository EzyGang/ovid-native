import asyncio
import importlib
import pkgutil
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from ovid_core.runtime.context import RunContext
from ovid_core.services import AgentServices
from ovid_core.tools.base import BaseTool

import ovid_native
from ovid_native.ast.capability import AstCapability
from ovid_native.fff.capability import FffCapability
from ovid_native.files.capability import WorkspaceFilesCapability
from ovid_native.files.edit_modes import EditMode
from ovid_native.search.capability import SearchCapability
from ovid_native.workspace.capability import WorkspaceToolCapability
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


def test_model_facing_native_text_never_mentions_lsp(tmp_path: Path) -> None:
    for module in pkgutil.walk_packages(ovid_native.__path__, prefix='ovid_native.'):
        importlib.import_module(module.name)
    tools: list[type[BaseTool[Any, Any, Any]]] = []
    pending: list[type[BaseTool[Any, Any, Any]]] = [BaseTool]
    while pending:
        subclasses = pending.pop().__subclasses__()
        tools.extend(subclasses)
        pending.extend(subclasses)
    descriptions = [getattr(tool, 'description', '') for tool in tools if tool.__module__.startswith('ovid_native.')]
    workspace = NativeWorkspaceSession(root=tmp_path)
    services = AgentServices((create_workspace_binding(workspace),))
    capabilities = (
        WorkspaceFilesCapability[None](),
        SearchCapability[None](),
        FffCapability[None](include_glob=True),
        AstCapability[None](),
    )
    bound = [capability.bind(services) for capability in capabilities]
    instructions = [text for capability in bound for text in capability.contributions.instructions]
    texts = [*descriptions, *instructions, *(capability.description for capability in bound)]
    asyncio.run(workspace.close())

    assert len(descriptions) >= 10
    assert all('LSP' not in text for text in texts)


def test_capability_overrides_change_tool_text_and_keep_presentation(tmp_path: Path) -> None:
    workspace = NativeWorkspaceSession(root=tmp_path, edit_mode=EditMode.HASHLINE)
    services = AgentServices((create_workspace_binding(workspace),))
    files = WorkspaceFilesCapability[None](
        descriptions={'write': 'X'},
        wire_names={'edit.hashline': 'patch_file', 'edit.replace': 'patch_file'},
        instructions='Use the files.',
    ).bind(services)
    fff = FffCapability[None](include_glob=True, wire_names={'grep': 'fff_grep', 'glob': 'fff_glob'}).bind(services)

    write = files.contributions.tools[0].build_descriptor(source='test')
    (edit,) = asyncio.run(files.contributions.toolsets[0].get_tools(cast('RunContext[None]', None)))
    fff_instructions = fff.contributions.instructions[0]
    asyncio.run(workspace.close())

    assert (write.name, write.description) == ('write', 'X')
    assert files.contributions.instructions == ('Use the files.',)
    assert edit.build_descriptor(source='test').name == 'patch_file'
    assert edit.presentation.input_format == 'text'
    assert edit.presentation.grammar is not None
    assert 'Use fff_glob for exact path discovery.' in fff_instructions
    assert 'Use fff_grep for typo-tolerant' in fff_instructions
    assert 'Use multi_grep for literal OR searches' in fff_instructions


@pytest.mark.parametrize(
    'build',
    [
        pytest.param(lambda: SearchCapability[None](wire_names={'read': 'read'}), id='unknown-key'),
        pytest.param(lambda: FffCapability[None](descriptions={'glob': 'Find paths.'}), id='disabled-tool'),
        pytest.param(lambda: AstCapability[None](wire_names={'grep': 'ast grep'}), id='invalid-wire-name'),
        pytest.param(lambda: SearchCapability[None](wire_names={'glob': 'grep'}), id='duplicate-wire-name'),
        pytest.param(lambda: WorkspaceFilesCapability[None](wire_names={'write': 'edit'}), id='duplicate-edit-name'),
        pytest.param(lambda: AstCapability[None](descriptions={'grep': ''}), id='empty-description'),
        pytest.param(lambda: SearchCapability[None](instructions=''), id='empty-instructions'),
    ],
)
def test_capability_rejects_invalid_tool_overrides(build: Callable[[], WorkspaceToolCapability[None]]) -> None:
    with pytest.raises(WorkspaceConfigurationError):
        build()
