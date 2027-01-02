from dataclasses import dataclass, field
from pathlib import Path

import pytest
from ovid_core.capabilities.base import CapabilityContributions
from ovid_core.services import AgentServiceCompatibilityError, AgentServices
from pytest_mock import MockerFixture

from ovid_native import _native
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.capability import WorkspaceCapability
from ovid_native.workspace.errors import (
    WorkspaceClosedError,
    WorkspaceConfigurationError,
    WorkspaceOperationUnavailableError,
)
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


class GitService:
    def __init__(
        self,
        session: WorkspaceSession,
        *,
        extension_id: str = 'acme.git',
        closes: list[str] | None = None,
    ) -> None:
        self.id = extension_id
        self.session = session
        self.files = session.files
        self.closes = closes if closes is not None else []

    async def close(self) -> None:
        self.closes.append(self.id)


class FailingService(GitService):
    async def close(self) -> None:
        await super().close()
        raise RuntimeError(f'{self.id} failed')


@dataclass(frozen=True, slots=True, kw_only=True)
class GitCapability(WorkspaceCapability[None]):
    id: str = field(default='acme.git_tools', init=False)
    description: str = field(default='Git tools', init=False)

    def _get_required_operations(self) -> frozenset[WorkspaceOperation]:
        return frozenset((WorkspaceOperation.FILES,))

    def _get_required_features(self) -> frozenset[str]:
        return super()._get_required_features() | {'acme.git'}

    def _contribute(self, session: WorkspaceSession) -> CapabilityContributions[None]:
        return CapabilityContributions(instructions=session.get_extension('acme.git', GitService).id)


async def test_capability_binds_only_when_extension_feature_is_registered(tmp_path: Path) -> None:
    session = WorkspaceSessionBuilder.create_native(root=tmp_path).with_extension(GitService).build()
    async with NativeWorkspaceSession(root=tmp_path) as plain:
        bound = GitCapability().bind(AgentServices((create_workspace_binding(session),)))

        assert GitCapability().requirements[0].required_features == {'files', 'acme.git'}
        assert bound.contributions.instructions == 'acme.git'
        assert session.features == {operation.value for operation in session.operations} | {'acme.git'}
        with pytest.raises(AgentServiceCompatibilityError, match=r'requires unavailable operations \[acme\.git\]'):
            GitCapability().bind(AgentServices((create_workspace_binding(plain),)))
        await session.close()


@pytest.mark.parametrize(
    ('ids', 'message'),
    [
        (('git',), 'globally namespaced: git'),
        (('files',), 'globally namespaced: files'),
        (('acme.git', 'acme.git'), 'Duplicate workspace extension: acme.git'),
    ],
)
def test_session_rejects_invalid_extension_ids_and_closes_them(
    tmp_path: Path,
    mocker: MockerFixture,
    ids: tuple[str, ...],
    message: str,
) -> None:
    native_close = mocker.spy(_native, 'close_workspace')
    closes: list[str] = []
    factories = tuple(
        lambda session, extension_id=extension_id: GitService(session, extension_id=extension_id, closes=closes)
        for extension_id in ids
    )

    with pytest.raises(WorkspaceConfigurationError, match=message):
        NativeWorkspaceSession(root=tmp_path, extensions=factories)

    assert closes == list(reversed(ids))
    native_close.assert_called_once()


async def test_session_resolves_extension_by_id_and_type(tmp_path: Path) -> None:
    async with NativeWorkspaceSession(root=tmp_path, extensions=(GitService,)) as session:
        git = session.get_extension('acme.git', GitService)

        assert git.session is session
        assert git.files is session.files
        with pytest.raises(WorkspaceConfigurationError, match='acme.git is not a FailingService'):
            session.get_extension('acme.git', FailingService)
        with pytest.raises(WorkspaceOperationUnavailableError, match='unavailable: acme.lsp'):
            session.get_extension('acme.lsp', GitService)
        with pytest.raises(WorkspaceOperationUnavailableError, match='not registered: files'):
            session.get_extension('files', GitService)
    with pytest.raises(WorkspaceClosedError):
        session.get_extension('acme.git', GitService)


async def test_close_closes_extensions_in_reverse_order_before_native_services(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    events: list[str] = []
    native_close = _native.close_workspace

    def close_native(workspace: _native.NativeWorkspace) -> None:
        events.append('native')
        native_close(workspace)

    mocker.patch.object(_native, 'close_workspace', side_effect=close_native)
    fff = mocker.Mock(close=mocker.AsyncMock(side_effect=lambda: events.append('fff')))
    session = NativeWorkspaceSession(
        root=tmp_path,
        fff_provider=fff,
        extensions=(
            lambda session: GitService(session, extension_id='acme.first', closes=events),
            lambda session: GitService(session, extension_id='acme.second', closes=events),
        ),
    )

    await session.close()

    assert events == ['acme.second', 'acme.first', 'fff', 'native']


async def test_failing_extension_close_does_not_skip_others(tmp_path: Path, mocker: MockerFixture) -> None:
    native_close = mocker.spy(_native, 'close_workspace')
    closes: list[str] = []
    session = NativeWorkspaceSession(
        root=tmp_path,
        extensions=(
            lambda session: FailingService(session, extension_id='acme.first', closes=closes),
            lambda session: GitService(session, extension_id='acme.second', closes=closes),
            lambda session: FailingService(session, extension_id='acme.third', closes=closes),
        ),
    )

    with pytest.raises(RuntimeError, match='acme.third failed'):
        await session.close()

    assert closes == ['acme.third', 'acme.second', 'acme.first']
    native_close.assert_called_once()


async def test_factory_failure_closes_created_extensions_and_native_handle(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    native_close = mocker.spy(_native, 'close_workspace')
    closes: list[str] = []

    def raise_factory_error(session: WorkspaceSession) -> GitService:
        raise RuntimeError('factory failed')

    # The test runs in an event loop, as an application that builds its session in an async function.
    with pytest.raises(RuntimeError, match='factory failed') as raised:
        NativeWorkspaceSession(
            root=tmp_path,
            extensions=(
                lambda session: GitService(session, extension_id='acme.first', closes=closes),
                lambda session: FailingService(session, extension_id='acme.second', closes=closes),
                raise_factory_error,
            ),
        )

    assert closes == ['acme.second', 'acme.first']
    assert raised.value.__notes__ == ['Workspace cleanup failed: acme.second failed']
    native_close.assert_called_once()


async def test_edit_mode_provider_may_require_extension_feature(tmp_path: Path, mocker: MockerFixture) -> None:
    provider = mocker.Mock(id='acme.git_patch', required_operations=frozenset((WorkspaceOperation.FILES, 'acme.git')))

    async with NativeWorkspaceSession(
        root=tmp_path, edit_mode_providers=(provider,), extensions=(GitService,)
    ) as session:
        native_close = mocker.spy(_native, 'close_workspace')

        assert session.edit_mode_providers == (provider,)
        with pytest.raises(
            WorkspaceConfigurationError, match='requires unavailable operations: acme.git_patch: acme.git'
        ):
            NativeWorkspaceSession(root=tmp_path, edit_mode_providers=(provider,))
        native_close.assert_called_once()
