from ovid_native.documents.engine import DocumentsEngine
from ovid_native.documents.models import DocumentLimits
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.service import NativeWorkspaceSession


class DocumentsExtension:
    """The `ovid_native.documents` workspace extension. It holds the documents engine of one session."""

    id = 'ovid_native.documents'

    def __init__(self, engine: DocumentsEngine) -> None:
        self.engine = engine

    async def close(self) -> None:
        self.engine.close()


def documents_extension(session: WorkspaceSession, *, limits: DocumentLimits | None = None) -> DocumentsExtension:
    """Create the documents extension for a rooted `NativeWorkspaceSession` without provider overrides.

    Register it with `WorkspaceSessionBuilder.with_extension(documents_extension)`. Use `functools.partial` to set
    other limits.
    """
    if not isinstance(session, NativeWorkspaceSession):
        raise WorkspaceConfigurationError('The documents extension requires a NativeWorkspaceSession')
    shared = session.extension_workspace_v1()

    return DocumentsExtension(DocumentsEngine(shared.workspace, limits=limits))
