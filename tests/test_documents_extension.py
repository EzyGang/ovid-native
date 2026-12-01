import asyncio
from pathlib import Path
from typing import cast

import pytest
from documents_fixtures import documents_extension_of, documents_session
from ovid_core.services import AgentServiceCompatibilityError, AgentServices
from pytest_mock import MockerFixture

from ovid_native.documents.capability import DocumentsCapability
from ovid_native.documents.extension import documents_extension
from ovid_native.documents.models import DocumentInspectRequest
from ovid_native.documents.tools import ExtractTool, InspectTool, ReadTableTool
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.errors import (
    WorkspaceClosedError,
    WorkspaceConfigurationError,
    WorkspaceOperationUnavailableError,
)
from ovid_native.workspace.models import WorkspaceFilesProvider, WorkspaceSession
from ovid_native.workspace.operations import WorkspaceOperation
from ovid_native.workspace.service import NativeWorkspaceSession, workspace_binding


def test_rootless_override_and_custom_sessions_cannot_register_documents(tmp_path: Path, mocker: MockerFixture) -> None:
    rootless = WorkspaceSessionBuilder().with_files_provider(cast('WorkspaceFilesProvider', mocker.Mock()))
    rootless.with_observation_store(mocker.Mock()).with_extension(documents_extension)
    override = WorkspaceSessionBuilder.native(root=tmp_path).with_extension(documents_extension)
    override.with_files_provider(cast('WorkspaceFilesProvider', mocker.Mock()))

    with pytest.raises(WorkspaceConfigurationError, match='Rootless workspace session has no extension workspace'):
        rootless.build()
    with pytest.raises(WorkspaceConfigurationError, match='provider overrides has no extension workspace'):
        override.build()
    with pytest.raises(WorkspaceConfigurationError, match='requires a NativeWorkspaceSession'):
        documents_extension(cast('WorkspaceSession', mocker.Mock()))
    with pytest.raises(WorkspaceOperationUnavailableError, match='change_events'):
        NativeWorkspaceSession(
            root=tmp_path,
            enabled_operations=frozenset((WorkspaceOperation.FILES,)),
            extensions=(documents_extension,),
        )


def test_session_close_closes_the_documents_engine(tmp_path: Path) -> None:
    (tmp_path / 'notes.txt').write_text('notes')
    session = documents_session(tmp_path)
    engine = documents_extension_of(session).engine

    asyncio.run(session.close())

    with pytest.raises(WorkspaceClosedError, match='Documents engine is closed'):
        asyncio.run(engine.inspect(DocumentInspectRequest(path='notes.txt')))


def test_capability_binds_only_to_sessions_with_the_documents_extension(tmp_path: Path) -> None:
    session = documents_session(tmp_path)
    plain = NativeWorkspaceSession(root=tmp_path)

    bound = DocumentsCapability[None](wire_names={'inspect': 'stat_file'}).bind(
        AgentServices((workspace_binding(session),))
    )

    tools = bound.contributions.tools
    assert DocumentsCapability.serialization_name() == 'ovid_native.documents'
    assert DocumentsCapability[None]().requirements[0].required_features == {'change_events', 'ovid_native.documents'}
    assert [type(tool) for tool in tools] == [InspectTool, ExtractTool, ReadTableTool]
    assert [tool.presentation.wire_name for tool in tools] == ['stat_file', 'extract_document', 'read_table']
    assert bound.contributions.instructions is not None
    with pytest.raises(AgentServiceCompatibilityError, match=r'ovid_native\.documents'):
        DocumentsCapability[None]().bind(AgentServices((workspace_binding(plain),)))
    asyncio.run(session.close())
    asyncio.run(plain.close())
