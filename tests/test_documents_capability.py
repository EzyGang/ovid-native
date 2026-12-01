import asyncio
from pathlib import Path
from typing import Any

import pytest
from documents_fakes import FakeReader, SlowReader, call, document_tools
from ovid_core.capabilities.specs import CapabilityTypeRegistry
from ovid_core.config.models import CapabilitySpecConfig
from ovid_core.errors import ConfigurationError
from ovid_core.plugins import PluginActivationContext, PluginRegistrar
from ovid_core.services import AgentServiceBinding, AgentServices
from pydantic import JsonValue
from pytest_mock import MockerFixture

from ovid_native.documents import DocumentLimits, DocumentReader, DocumentsCapability
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.operations import WORKSPACE_SERVICE_KEY, workspace_ref
from ovid_native.workspace.plugins import (
    activate_workspace_services,
    require_workspace_builder,
    workspace_builder_binding,
)


class PlainExtension:
    id = 'acme.plain'

    async def close(self) -> None:
        pass


def test_reader_from_with_extension_serves_every_tool(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('notes')
    reader = FakeReader()
    session = WorkspaceSessionBuilder.native(root=tmp_path).with_extension(lambda _: reader).build()
    session_with_plain = (
        WorkspaceSessionBuilder.native(root=tmp_path).with_extension(lambda _: PlainExtension()).build()
    )
    tools = document_tools(session)

    async def run() -> None:
        inspected = await call(tools, 'inspect_file', path='notes.txt')
        extracted = await call(tools, 'extract_document', path='notes.txt')
        table = await call(tools, 'read_table', path='notes.txt')

        assert inspected.metadata['readers'] == ['acme.reader']
        assert 'readers:\n- acme.reader: extract, table' in str(inspected.content)
        assert extracted.metadata['reader'] == 'acme.reader'
        assert str(extracted.content).startswith('## Page 1: Intro\n\npage 1\n\n## Page 2\n\npage 2')
        assert table.metadata['reader'] == 'acme.reader'
        assert [call[0] for call in reader.calls] == [(tmp_path / 'notes.txt').resolve()] * 2
        no_reader = await call(document_tools(session_with_plain), 'inspect_file', path='notes.txt')
        assert no_reader.metadata['readers'] == []
        await session.close()
        await session_with_plain.close()

    asyncio.run(run())
    assert isinstance(reader, DocumentReader)
    assert not isinstance(PlainExtension(), DocumentReader)
    assert reader.closed


def test_plugin_configurator_adds_a_reader_to_a_plugin_workspace(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('notes')

    def provide(*, context: PluginActivationContext, config: dict[str, JsonValue]) -> AgentServiceBinding[Any]:
        del context, config
        return workspace_builder_binding(WorkspaceSessionBuilder.native(root=tmp_path), provider_id='acme.workspace')

    def configure(
        binding: AgentServiceBinding[Any],
        *,
        context: PluginActivationContext,
        config: dict[str, JsonValue],
    ) -> AgentServiceBinding[Any]:
        del context, config
        require_workspace_builder(binding).with_extension(lambda _: FakeReader(reader_id='acme.plugin_reader'))
        return binding

    async def run() -> None:
        registrar = PluginRegistrar()
        registrar.register_service_provider_factory(id='acme.workspace', factory=provide)
        registrar.register_service_configurator_factory(
            id='acme.documents', provider_id='acme.workspace', factory=configure
        )
        selected = registrar.select_service_factories(providers=('acme.workspace',), configurators=('acme.documents',))
        async with await activate_workspace_services(
            selected, context=PluginActivationContext(services=AgentServices())
        ) as activated:
            tools = document_tools(activated.services.resolve(workspace_ref()))
            for name in ('inspect_file', 'extract_document', 'read_table'):
                result = await call(tools, name, path='notes.txt')
                assert 'acme.plugin_reader' in {result.metadata.get('reader'), *result.metadata.get('readers', [])}

    asyncio.run(run())


def test_two_readers_of_one_format_need_prefer(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('notes')
    session = (
        WorkspaceSessionBuilder.native(root=tmp_path)
        .with_extension(lambda _: FakeReader(reader_id='acme.first', formats=frozenset({'.txt'})))
        .with_extension(lambda _: FakeReader(reader_id='acme.second', formats=frozenset({'.TXT', 'text/csv'})))
        .build()
    )

    with pytest.raises(WorkspaceConfigurationError, match=r'acme\.first, acme\.second all read \.txt'):
        document_tools(session)
    with pytest.raises(WorkspaceConfigurationError, match=r"names no reader of its format: \['\.txt=acme\.third'\]"):
        document_tools(session, prefer={'.txt': 'acme.third'})
    with pytest.raises(WorkspaceConfigurationError, match=r"\['\.pdf=acme\.first'\]"):
        document_tools(session, prefer={'.TXT': 'acme.second', '.pdf': 'acme.first'})
    tools = document_tools(session, prefer={'.TXT': 'acme.second'})

    result = asyncio.run(call(tools, 'extract_document', path='notes.txt'))

    assert result.metadata['reader'] == 'acme.second'
    asyncio.run(session.close())


def test_rootless_session_is_refused(mocker: MockerFixture) -> None:
    session = WorkspaceSessionBuilder().with_search_provider(mocker.Mock()).build()

    with pytest.raises(
        WorkspaceConfigurationError, match='ovid_native.documents requires a workspace session with a root'
    ):
        document_tools(session)

    asyncio.run(session.close())


def test_capability_is_json_constructible_and_needs_no_session_change() -> None:
    registry = CapabilityTypeRegistry((DocumentsCapability,))
    spec = CapabilitySpecConfig(
        type='ovid_native.documents',
        args={'prefer': {'.csv': 'acme.csv'}, 'limits': {'max_rows': 10}, 'wire_names': {'read_table': 'table'}},
    )

    capability = asyncio.run(registry.build(spec, credentials={}, resolver=None))
    default = asyncio.run(
        registry.build(CapabilitySpecConfig(type='ovid_native.documents'), credentials={}, resolver=None)
    )

    assert isinstance(capability, DocumentsCapability)
    assert capability.prefer == {'.csv': 'acme.csv'}
    assert capability.limits == DocumentLimits(max_rows=10)
    assert capability.wire_names == {'read_table': 'table'}
    assert capability.requirements[0].required_features == frozenset()
    assert capability.requirements[0].api_version == WORKSPACE_SERVICE_KEY.api_version == 9
    assert isinstance(default, DocumentsCapability)
    assert default.limits == DocumentLimits()
    for args in ({'limits': {'max_rows': 0}}, {'wire_names': {'unknown': 'name'}}):
        with pytest.raises(ConfigurationError, match="'ovid_native.documents' rejected its arguments"):
            asyncio.run(
                registry.build(
                    CapabilitySpecConfig(type='ovid_native.documents', args=args), credentials={}, resolver=None
                )
            )


def test_slow_reader_owns_cancellation(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('notes')
    reader = SlowReader()
    session = WorkspaceSessionBuilder.native(root=tmp_path).with_extension(lambda _: reader).build()
    tools = document_tools(session)

    async def run() -> None:
        task = asyncio.create_task(call(tools, 'extract_document', path='notes.txt'))
        await reader.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await session.close()

    asyncio.run(run())

    assert reader.cancelled
    assert all(tool.timeout_seconds is None for tool in tools.values())
