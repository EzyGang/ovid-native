from pathlib import Path

import pytest
from ovid_core.services import AgentServiceCompatibilityError, AgentServices
from pytest_mock import MockerFixture
from tool_support import build_rewrite

from ovid_native.ast import AstProposalNotFoundError, AstProposalStaleError, AstRewriteApplyRequest, AstSearchRequest
from ovid_native.fff import FffCapability, FffConfigurationError, FffEngine, FffFindRequest
from ovid_native.search import GlobRequest
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.errors import (
    WorkspaceClosedError,
    WorkspaceConfigurationError,
    WorkspaceOperationUnavailableError,
)
from ovid_native.workspace.models import WorkspaceSessionId
from ovid_native.workspace.operations import WorkspaceOperation, create_workspace_ref
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding
from ovid_native.workspace.stores import NativeObservationStore


async def test_session_identity_binding_and_shared_native_handle(tmp_path: Path) -> None:
    first = NativeWorkspaceSession(root=tmp_path)
    async with NativeWorkspaceSession(root=tmp_path) as second:
        binding = create_workspace_binding(first, name='project')

        assert first.id != second.id
        assert len(first.id.root) >= 22
        assert str(tmp_path) not in first.id.root
        assert binding.ref == create_workspace_ref('project')
        assert binding.identity == first.id.root
        assert binding.features == frozenset(
            ('files', 'command', 'command_jobs', 'observations', 'change_events', 'search', 'ast', 'fff')
        )
        assert first.operations == frozenset(
            (
                WorkspaceOperation.FILES,
                WorkspaceOperation.COMMAND,
                WorkspaceOperation.COMMAND_JOBS,
                WorkspaceOperation.OBSERVATIONS,
                WorkspaceOperation.CHANGE_EVENTS,
                WorkspaceOperation.SEARCH,
                WorkspaceOperation.AST,
                WorkspaceOperation.FFF,
            )
        )
        retained_ast = first.ast
        retained_fff = first.fff
        assert (await retained_fff.get_status()).state == 'new'

        await first.close()
        with pytest.raises(WorkspaceClosedError):
            await retained_ast.search(AstSearchRequest(pattern='print($A)'))
        with pytest.raises(WorkspaceClosedError):
            await retained_fff.get_status()


async def test_builder_overrides_one_provider_and_rejects_invalid_choices(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    search = mocker.Mock()
    command = mocker.Mock()
    builder = (
        WorkspaceSessionBuilder.create_native(root=tmp_path).with_command_provider(command).with_search_provider(search)
    )
    session = builder.build()
    jobs = mocker.Mock(spec=['start', 'poll', 'write', 'resize', 'signal', 'wait', 'list'])
    jobs_session = WorkspaceSessionBuilder.create_native(root=tmp_path).with_command_jobs_provider(jobs).build()

    assert session.search is search
    assert session.command is command
    assert session.command_jobs is not command
    assert jobs_session.command_jobs is jobs
    assert jobs_session.command is not jobs
    await jobs_session.close()
    assert session.ast is not None
    assert session.fff is not None

    with pytest.raises(WorkspaceConfigurationError, match='already selected'):
        WorkspaceSessionBuilder.create_native(root=tmp_path).with_search_provider(search).with_search_provider(search)
    empty = mocker.Mock(spec=[])
    native = WorkspaceSessionBuilder.create_native(root=tmp_path)
    missing = (
        (native.with_command_provider, 'COMMAND', 'execute'),
        (native.with_command_jobs_provider, 'COMMAND_JOBS', 'start, poll, write, resize, signal, wait, list'),
        (
            native.with_files_provider,
            'FILES',
            'read, read_file, read_bytes, list_directory, read_directory_tree, write_file, delete_file, move_file, '
            'replace, patch, apply_patch, apply_hashline',
        ),
        (native.with_ast_provider, 'AST', 'search, preview_rewrite, apply_rewrite, list_rewrite_paths'),
        (native.with_fff_provider, 'FFF', 'start, wait_ready, find, grep, grep_multiple, close'),
        (native.with_view_provider, 'VIEW', 'acquire_view, get_current_revision'),
    )
    for select, name, methods in missing:
        with pytest.raises(WorkspaceConfigurationError, match=f'^{name} provider is missing .* operations: {methods}$'):
            select(empty)
    ast = mocker.Mock()
    fff = mocker.Mock(close=mocker.AsyncMock())
    configured = WorkspaceSessionBuilder.create_native(root=tmp_path).with_ast_provider(ast).with_fff_provider(fff)
    configured_session = configured.build()
    assert configured_session.ast is ast
    assert configured_session.fff is fff
    files_provider = configured_session.files
    with pytest.raises(WorkspaceConfigurationError, match='AST provider'):
        configured.with_ast_provider(ast)
    with pytest.raises(WorkspaceConfigurationError, match='FFF provider'):
        configured.with_fff_provider(fff)
    await configured_session.close()
    with pytest.raises(WorkspaceConfigurationError, match='already built'):
        builder.build()
    with pytest.raises(WorkspaceConfigurationError):
        NativeWorkspaceSession(root=tmp_path / 'missing')
    with pytest.raises(FffConfigurationError):
        FffEngine(root=tmp_path / 'missing')

    await session.close()

    with pytest.raises(WorkspaceConfigurationError, match='Rootless workspace requires explicit providers'):
        WorkspaceSessionBuilder().build()
    with pytest.raises(WorkspaceConfigurationError, match='explicit observation store'):
        WorkspaceSessionBuilder().with_files_provider(files_provider).build()
    with pytest.raises(WorkspaceConfigurationError, match='observation store requires a files provider'):
        WorkspaceSessionBuilder().with_search_provider(search).with_observation_store(NativeObservationStore()).build()
    rootless_search = WorkspaceSessionBuilder().with_search_provider(search).build()
    assert rootless_search.operations == frozenset((WorkspaceOperation.SEARCH,))
    await rootless_search.close()
    async with NativeWorkspaceSession(root=tmp_path, files_provider=mocker.Mock()) as default_store:
        assert default_store.observations.session_id == default_store.id
    rootless = (
        WorkspaceSessionBuilder()
        .with_files_provider(files_provider)
        .with_search_provider(search)
        .with_observation_store(NativeObservationStore())
        .build()
    )
    assert rootless.operations == frozenset(
        (
            WorkspaceOperation.FILES,
            WorkspaceOperation.CHANGE_EVENTS,
            WorkspaceOperation.SEARCH,
            WorkspaceOperation.OBSERVATIONS,
        )
    )
    with pytest.raises(WorkspaceOperationUnavailableError, match='ast'):
        _ = rootless.ast
    await rootless.close()
    view = mocker.Mock(acquire_view=mocker.Mock())
    view_session = (
        WorkspaceSessionBuilder.create_native(root=tmp_path).with_view_provider(view).with_edit_mode('hashline').build()
    )
    assert view_session.view is view
    await view_session.close()
    with pytest.raises(WorkspaceConfigurationError, match='requires an explicit files provider'):
        WorkspaceSessionBuilder.create_native(root=tmp_path).with_view_provider(view).with_native_ast().build()
    search_view_session = (
        WorkspaceSessionBuilder.create_native(root=tmp_path).with_view_provider(view).with_native_search().build()
    )
    await search_view_session.close()


def test_builder_validates_custom_edit_mode_names_duplicates_and_operations(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    provider = mocker.Mock(id='example.semantic_patch', required_operations=frozenset((WorkspaceOperation.FILES,)))
    duplicate = mocker.Mock(id=provider.id, required_operations=provider.required_operations)
    builder = WorkspaceSessionBuilder.create_native(root=tmp_path).with_edit_mode_provider(provider)

    with pytest.raises(WorkspaceConfigurationError, match='Duplicate workspace edit mode provider'):
        builder.with_edit_mode_provider(duplicate)

    unnamespaced = mocker.Mock(id='semantic_patch', required_operations=frozenset((WorkspaceOperation.FILES,)))
    with pytest.raises(WorkspaceConfigurationError, match='globally namespaced'):
        WorkspaceSessionBuilder.create_native(root=tmp_path).with_edit_mode_provider(unnamespaced)

    unavailable = mocker.Mock(id='example.view_patch', required_operations=frozenset((WorkspaceOperation.VIEW,)))
    with pytest.raises(WorkspaceConfigurationError, match='requires unavailable operations'):
        WorkspaceSessionBuilder.create_native(root=tmp_path).with_edit_mode_provider(unavailable).build()

    with pytest.raises(WorkspaceConfigurationError, match='Duplicate workspace edit mode provider'):
        NativeWorkspaceSession(root=tmp_path, edit_mode_providers=(provider, duplicate))
    with pytest.raises(WorkspaceConfigurationError, match='globally namespaced'):
        NativeWorkspaceSession(root=tmp_path, edit_mode_providers=(unnamespaced,))

    invalid = mocker.Mock(id='example.invalid_patch', required_operations={'files'})
    with pytest.raises(WorkspaceConfigurationError, match='invalid required operations'):
        NativeWorkspaceSession(root=tmp_path, edit_mode_providers=(invalid,))


async def test_close_is_idempotent_closes_native_handle_on_provider_failure(
    tmp_path: Path,
    mocker: MockerFixture,
) -> None:
    fff = mocker.Mock(
        start=mocker.AsyncMock(),
        wait_ready=mocker.AsyncMock(),
        find=mocker.AsyncMock(),
        grep=mocker.AsyncMock(),
        grep_multiple=mocker.AsyncMock(),
        close=mocker.AsyncMock(side_effect=RuntimeError('close failed')),
    )
    session = NativeWorkspaceSession(root=tmp_path, fff_provider=fff)
    search = session.search

    with pytest.raises(RuntimeError, match='close failed'):
        await session.close()

    await session.close()
    fff.close.assert_awaited_once()
    with pytest.raises(WorkspaceClosedError):
        _ = session.search
    with pytest.raises(WorkspaceClosedError):
        await search.glob(GlobRequest(patterns=('.',)))


def test_capability_rejects_workspace_without_required_operation(mocker: MockerFixture) -> None:
    session = mocker.Mock(
        id=WorkspaceSessionId('opaque-session-id-123456789'), features=frozenset((WorkspaceOperation.SEARCH.value,))
    )
    services = AgentServices((create_workspace_binding(session),))

    with pytest.raises(AgentServiceCompatibilityError, match='unavailable operations'):
        FffCapability[None]().bind(services)


def test_glob_only_fff_capability_requires_search_only(mocker: MockerFixture) -> None:
    session = mocker.Mock(
        id=WorkspaceSessionId('opaque-session-id-123456789'), features=frozenset((WorkspaceOperation.SEARCH.value,))
    )
    services = AgentServices((create_workspace_binding(session),))

    capability = FffCapability[None](
        include_glob=True,
        include_find_files=False,
        include_grep=False,
        include_multi_grep=False,
    ).bind(services)

    assert [tool.id for tool in capability.contributions.tools] == ['ovid_native.fff.glob']


async def test_ast_proposals_are_scoped_to_one_session(tmp_path: Path) -> None:
    source = tmp_path / 'sample.py'
    source.write_text('print(1)\n')
    first = NativeWorkspaceSession(root=tmp_path)
    async with NativeWorkspaceSession(root=tmp_path) as second:
        preview = await first.ast.preview_rewrite(
            build_rewrite('print($A)', 'logger.info($A)', 'sample.py', language='python')
        )
        stale = await first.ast.preview_rewrite(
            build_rewrite('print($A)', 'logger.debug($A)', 'sample.py', language='python')
        )
        await first.fff.wait_ready(timeout_seconds=10.0)
        await first.fff.find(FffFindRequest(query='sample'))

        with pytest.raises(AstProposalNotFoundError):
            await second.ast.apply_rewrite(AstRewriteApplyRequest(proposal_id=preview.proposal_id))

        await first.ast.apply_rewrite(AstRewriteApplyRequest(proposal_id=preview.proposal_id))
        with pytest.raises(AstProposalStaleError):
            await first.ast.apply_rewrite(AstRewriteApplyRequest(proposal_id=stale.proposal_id))
        await first.fff.find(FffFindRequest(query='sample'))
        assert source.read_text() == 'logger.info(1)\n'
        await first.close()
