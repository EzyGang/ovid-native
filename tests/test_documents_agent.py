import asyncio
from pathlib import Path
from typing import cast

from documents_fixtures import documents_session, pdf
from ovid_core.agents import AgentDefinition, AgentFactory
from ovid_core.config.models import ModelConfig, OvidConfig
from ovid_core.routing.factory import ModelFactory
from ovid_core.routing.models import ModelCapabilities, ModelHandle, ModelRef
from ovid_core.services import AgentServices
from pydantic_ai import BinaryContent, ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.profiles import ModelProfile
from pytest_mock import MockerFixture

from ovid_native.documents.capability import DocumentsCapability
from ovid_native.workspace.service import workspace_binding


def test_extract_sends_markdown_and_the_original_pdf_to_the_model(tmp_path: Path, mocker: MockerFixture) -> None:
    source = pdf(['Alpha page', 'Beta page', 'Gamma page'])
    (tmp_path / 'report.pdf').write_bytes(source)
    workspace = documents_session(tmp_path)
    returns: list[ToolReturnPart] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        returns.extend(part for message in messages for part in message.parts if isinstance(part, ToolReturnPart))
        if not returns:
            assert {tool.name for tool in info.function_tools} == {'inspect_file', 'extract_document', 'read_table'}
            return ModelResponse(
                parts=[ToolCallPart('extract_document', {'path': 'report.pdf', 'include_original': True})]
            )
        return ModelResponse(parts=[TextPart('read')])

    handle = ModelHandle(
        model_id='test',
        model_name='function',
        capabilities=ModelCapabilities(
            tools=True, json_schema_output=True, json_object_output=True, image_output=False, thinking=False
        ),
        runtime=FunctionModel(model, profile=ModelProfile(supports_document_input=True)),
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
        capabilities=(DocumentsCapability[None](),),
        services=AgentServices((workspace_binding(workspace),)),
    )

    async def run() -> str:
        agent = await factory.build(definition)
        result = await agent.run('Read the report.', deps=None)
        await workspace.close()
        return result.output

    assert asyncio.run(run()) == 'read'
    sent = returns[0]
    assert '## Page 3' in sent.model_response_str()
    assert [(file.data, file.media_type) for file in sent.files if isinstance(file, BinaryContent)] == [
        (source, 'application/pdf')
    ]
