import asyncio
import subprocess
import sys
from base64 import b64encode
from importlib import import_module
from io import BytesIO
from pathlib import Path

import pytest
from ovid_core.agents import AgentDefinition, AgentFactory
from ovid_core.config.models import ModelConfig, OvidConfig
from ovid_core.messages import AgentMessage, BinaryContent, TextContent, ToolReturnPart, UserPromptPart
from ovid_core.routing.models import ModelRef
from ovid_core.runtime import DeferredRunResult
from ovid_core.services import AgentServices
from ovid_core.testing import ScriptedModel
from PIL import Image
from pytest_mock import MockerFixture

from ovid_native.images.capability import ViewImageCapability
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


_buffer = BytesIO()
Image.new('RGB', (3, 2)).save(_buffer, 'PNG')
PNG = _buffer.getvalue()
QUESTION = 'What does the button say?'


def build_definition(**fields: object) -> AgentDefinition[None, str]:
    return AgentDefinition[None, str](model=ModelRef(name='main'), deps_type=type(None), output_type=str, **fields)


def run_agent(folder: Path, model: ScriptedModel, capability: ViewImageCapability[None]) -> list[ToolReturnPart]:
    async def run() -> tuple[AgentMessage, ...]:
        workspace = NativeWorkspaceSession(root=folder)
        services = AgentServices((create_workspace_binding(workspace),))
        agent = await build_factory(model).build(build_definition(capabilities=(capability,), services=services))
        result = await agent.run('Read the images.', deps=None)
        await workspace.close()
        return result.messages

    return [part for message in asyncio.run(run()) for part in message.parts if isinstance(part, ToolReturnPart)]


def build_factory(model: ScriptedModel) -> AgentFactory:
    config = OvidConfig(models={'main': ModelConfig(provider='test', model='scripted')})
    return AgentFactory(config=config, model_factory=model)


def test_the_vision_agent_answers_about_an_image_and_other_files_fail(tmp_path: Path) -> None:
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'ui.png').write_bytes(PNG)
    (project / 'big.png').write_bytes(PNG + bytes(100))
    (project / 'notes.txt').write_text('not an image\n')
    (tmp_path / 'outside.png').write_bytes(PNG)
    paths = ('ui.png', '../outside.png', 'big.png', 'notes.txt')
    main = ScriptedModel([('look', {'path': path, 'question': QUESTION}) for path in paths], 'It says Save.')
    vision = ScriptedModel('Save')
    capability = ViewImageCapability[None](
        agent=asyncio.run(build_factory(vision).build(build_definition())),
        model='vision-model',
        max_bytes=len(PNG) + 50,
        wire_names={'view': 'look'},
        instructions='Look at each image.',
    )

    answered, outside, big, text = run_agent(project, main, capability)

    [request] = vision.requests
    assert [part.content for part in request[-1].parts if isinstance(part, UserPromptPart)] == [
        (TextContent(content=QUESTION), BinaryContent(data=b64encode(PNG), media_type='image/png'))
    ]
    assert main.visible_tools[0] == {'look'}
    assert main.instructions[0] == 'Look at each image.'
    assert (answered.outcome, answered.content) == ('success', 'Save')
    assert answered.metadata == {'path': 'ui.png', 'width': 3, 'height': 2, 'model': 'vision-model'}
    assert [part.outcome for part in (outside, big, text)] == ['failed'] * 3
    assert 'outside.png' in str(outside.content)
    assert f'{len(PNG) + 100} bytes' in str(big.content)
    assert 'notes.txt is not a PNG, JPEG, GIF, or WebP image' in str(text.content)


def test_a_vision_agent_that_waits_for_a_tool_answer_fails_the_call(tmp_path: Path, mocker: MockerFixture) -> None:
    (tmp_path / 'ui.png').write_bytes(PNG)
    main = ScriptedModel(('view_image', {'path': 'ui.png', 'question': QUESTION}), 'No answer.')
    agent = mocker.Mock(run=mocker.AsyncMock(return_value=mocker.Mock(spec=DeferredRunResult)))

    [failed] = run_agent(tmp_path, main, ViewImageCapability[None](agent=agent, model='vision-model'))

    assert (failed.outcome, main.instructions) == ('failed', [None, None])
    assert 'deferred tool calls and gave no answer' in str(failed.content)


def test_a_missing_pillow_stops_only_the_image_tool_and_names_the_extra(mocker: MockerFixture) -> None:
    mocker.patch.dict(sys.modules, {'PIL': None})
    for name in ('ovid_core.read.images', 'ovid_native.images.tool'):
        sys.modules.pop(name, None)
    with pytest.raises(ModuleNotFoundError, match=r'requires the ovid-native\[images\] extra'):
        import_module('ovid_native.images.tool')

    script = (
        "import sys; sys.modules['PIL'] = None\n"
        'import ovid_native.files, ovid_native.search, ovid_native.fff, ovid_native.ast, ovid_native.images\n'
        'import ovid_native.snapshots.hook, ovid_native.workspace.builder, ovid_native.discovery.git'
    )
    subprocess.run((sys.executable, '-c', script), check=True)
