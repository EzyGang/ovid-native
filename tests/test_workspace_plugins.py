import asyncio
from pathlib import Path
from typing import Any

import pytest
from ovid_core.errors import PluginError
from ovid_core.plugins import PluginActivationContext, PluginRegistrar
from ovid_core.services import AgentServiceBinding, AgentServiceKey, AgentServiceRef, AgentServices
from pydantic import JsonValue
from pytest_mock import MockerFixture

from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.errors import WorkspaceClosedError
from ovid_native.workspace.models import WorkspaceSessionId
from ovid_native.workspace.operations import create_workspace_ref
from ovid_native.workspace.plugins import (
    ActivatedWorkspaceServices,
    activate_workspace_services,
    create_workspace_builder_binding,
    require_workspace_builder,
)


def test_plugin_activation_configures_builder_before_freeze_and_owns_lifecycle(tmp_path: Path) -> None:
    events: list[str] = []

    def provide_workspace(
        *,
        context: PluginActivationContext,
        config: dict[str, JsonValue],
    ) -> AgentServiceBinding[Any]:
        assert context.services.bindings == ()
        assert config == {'selected': True}
        events.append('provider')
        return create_workspace_builder_binding(
            WorkspaceSessionBuilder.create_native(root=tmp_path),
            provider_id='example.workspace',
        )

    def configure_workspace(
        binding: AgentServiceBinding[Any],
        *,
        context: PluginActivationContext,
        config: dict[str, JsonValue],
    ) -> AgentServiceBinding[Any]:
        assert context.services.bindings == ()
        assert config == {'mode': 'replace'}
        events.append('configurator')
        require_workspace_builder(binding).with_edit_mode('replace')
        return binding

    async def run() -> None:
        registrar = PluginRegistrar()
        registrar.register_service_provider_factory(id='example.workspace', factory=provide_workspace)
        registrar.register_service_configurator_factory(
            id='example.workspace.configure',
            provider_id='example.workspace',
            factory=configure_workspace,
        )
        selected = registrar.select_service_factories(
            providers=('example.workspace',),
            configurators=('example.workspace.configure',),
        )
        activated = await activate_workspace_services(
            selected,
            context=PluginActivationContext(services=AgentServices()),
            configs={
                'example.workspace': {'selected': True},
                'example.workspace.configure': {'mode': 'replace'},
            },
        )
        session = activated.services.resolve(create_workspace_ref())

        assert events == ['provider', 'configurator']
        assert session.edit_mode.current.mode == 'replace'
        assert activated.services.get_binding(create_workspace_ref()).provider == 'example.workspace'
        assert activated.services.get_binding(create_workspace_ref()).identity == session.id.root

        await activated.close()
        await activated.close()
        with pytest.raises(WorkspaceClosedError):
            _ = session.edit_mode.current

    asyncio.run(run())


def test_plugin_activation_rejects_binding_replacement_and_unknown_configuration(tmp_path: Path) -> None:
    def provide_workspace(
        *,
        context: PluginActivationContext,
        config: dict[str, JsonValue],
    ) -> AgentServiceBinding[Any]:
        del context, config
        return create_workspace_builder_binding(
            WorkspaceSessionBuilder.create_native(root=tmp_path),
            provider_id='example.workspace',
        )

    def replace_workspace(
        binding: AgentServiceBinding[Any],
        *,
        context: PluginActivationContext,
        config: dict[str, JsonValue],
    ) -> AgentServiceBinding[Any]:
        del context, config
        return AgentServiceBinding(
            ref=binding.ref,
            value=WorkspaceSessionBuilder.create_native(root=tmp_path),
            provider=binding.provider,
        )

    async def run() -> None:
        registrar = PluginRegistrar()
        registrar.register_service_provider_factory(id='example.workspace', factory=provide_workspace)
        registrar.register_service_configurator_factory(
            id='example.workspace.replace',
            provider_id='example.workspace',
            factory=replace_workspace,
        )
        with pytest.raises(PluginError, match='replaced its provider binding'):
            await _activate(registrar, 'example.workspace', configurators=('example.workspace.replace',))
        with pytest.raises(PluginError, match='unselected plugin factory'):
            await activate_workspace_services(
                registrar.select_service_factories(providers=('example.workspace',)),
                context=PluginActivationContext(services=AgentServices()),
                configs={'example.missing': {}},
            )

    asyncio.run(run())


def test_activated_services_close_every_session_and_raise_the_first_failure(mocker: MockerFixture) -> None:
    managed_session = mocker.Mock(close=mocker.AsyncMock())
    first_session = mocker.Mock(close=mocker.AsyncMock(side_effect=RuntimeError('later failure')))
    failing_session = mocker.Mock(close=mocker.AsyncMock(side_effect=RuntimeError('close failed')))

    async def run() -> None:
        managed = ActivatedWorkspaceServices(services=AgentServices(), _sessions=(managed_session,))
        async with managed as entered:
            assert entered is managed
        managed_session.close.assert_awaited_once()

        failing = ActivatedWorkspaceServices(services=AgentServices(), _sessions=(first_session, failing_session))
        with pytest.raises(RuntimeError, match='close failed'):
            await failing.close()
        first_session.close.assert_awaited_once()
        await failing.close()

    asyncio.run(run())


def test_plugin_adapter_rejects_invalid_bindings(tmp_path: Path, mocker: MockerFixture) -> None:
    builder = WorkspaceSessionBuilder.create_native(root=tmp_path)
    with pytest.raises(PluginError, match='unbuilt'):
        require_workspace_builder(
            AgentServiceBinding(ref=create_workspace_ref(), value='built', provider='example.workspace')
        )
    with pytest.raises(PluginError, match='globally namespaced'):
        create_workspace_builder_binding(builder, provider_id='workspace')

    other_service = AgentServiceRef(key=AgentServiceKey(id='example.other', api_version=1))
    bindings = (
        (create_workspace_ref(), 'example.other', 'mismatched provider binding'),
        (other_service, 'example.workspace', 'non-workspace service binding'),
    )
    for ref, provider, message in bindings:
        registrar = PluginRegistrar()
        registrar.register_service_provider_factory(
            id='example.workspace',
            factory=mocker.Mock(return_value=AgentServiceBinding(ref=ref, value=builder, provider=provider)),
        )
        with pytest.raises(PluginError, match=message):
            asyncio.run(_activate(registrar, 'example.workspace'))


def test_a_configurator_changes_only_the_binding_of_its_provider(tmp_path: Path, mocker: MockerFixture) -> None:
    configurator = mocker.Mock(side_effect=lambda binding, **_kwargs: binding)
    registrar = PluginRegistrar()
    _register_builder(registrar, mocker, tmp_path, 'example.workspace', name='first')
    _register_builder(registrar, mocker, tmp_path, 'example.other', name='second')
    registrar.register_service_configurator_factory(
        id='example.other.configure', provider_id='example.other', factory=configurator
    )

    async def run() -> None:
        activated = await _activate(
            registrar, 'example.workspace', 'example.other', configurators=('example.other.configure',)
        )
        await activated.close()

    asyncio.run(run())
    configurator.assert_called_once()
    assert configurator.call_args.args[0].provider == 'example.other'


def test_a_failed_activation_closes_the_built_sessions(tmp_path: Path, mocker: MockerFixture) -> None:
    session = mocker.Mock(id=WorkspaceSessionId('cleanup'), operations=frozenset())
    session.close = mocker.AsyncMock(side_effect=RuntimeError('cleanup failed'))
    mocker.patch.object(WorkspaceSessionBuilder, 'build', return_value=session)
    registrar = PluginRegistrar()
    _register_builder(registrar, mocker, tmp_path, 'example.first', name='first')
    registrar.register_service_provider_factory(
        id='example.second', factory=mocker.Mock(side_effect=RuntimeError('provider failed'))
    )

    with pytest.raises(RuntimeError, match='provider failed'):
        asyncio.run(_activate(registrar, 'example.first', 'example.second'))
    session.close.assert_awaited_once()


def _register_builder(
    registrar: PluginRegistrar, mocker: MockerFixture, root: Path, provider_id: str, *, name: str
) -> None:
    builder = WorkspaceSessionBuilder.create_native(root=root)
    binding = create_workspace_builder_binding(builder, provider_id=provider_id, name=name)
    registrar.register_service_provider_factory(id=provider_id, factory=mocker.Mock(return_value=binding))


async def _activate(
    registrar: PluginRegistrar, *providers: str, configurators: tuple[str, ...] = ()
) -> ActivatedWorkspaceServices:
    return await activate_workspace_services(
        registrar.select_service_factories(providers=providers, configurators=configurators),
        context=PluginActivationContext(services=AgentServices()),
    )
