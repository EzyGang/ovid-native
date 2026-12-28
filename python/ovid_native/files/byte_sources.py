from ovid_core.read import ResourceReadError

from ovid_native.files.byte_reads import WorkspaceBytesReadRequest
from ovid_native.workspace.errors import WorkspaceLimitError, WorkspacePathError
from ovid_native.workspace.models import WorkspaceFilesProvider


class WorkspaceFileStream:
    def __init__(self, *, provider: WorkspaceFilesProvider, path: str, max_bytes: int) -> None:
        self._provider = provider
        self._path = path
        self._max_bytes = max_bytes

    async def read_head(self, size: int) -> bytes:
        return await self._read_bytes(WorkspaceBytesReadRequest(path=self._path, max_bytes=size, prefix=True))

    async def read(self) -> bytes:
        return await self._read_bytes(WorkspaceBytesReadRequest(path=self._path, max_bytes=self._max_bytes))

    async def _read_bytes(self, request: WorkspaceBytesReadRequest) -> bytes:
        try:
            result = await self._provider.read_bytes(request)
        except WorkspaceLimitError as error:
            raise ResourceReadError('too_large', str(error)) from error
        except WorkspacePathError as error:
            raise ResourceReadError('not_found', str(error)) from error

        return result.data


class MissingFile:
    """Give no head bytes, so the router reads the path as text, and fail a format read with `error`."""

    def __init__(self, error: ResourceReadError) -> None:
        self._error = error

    async def read_head(self, size: int) -> bytes:
        del size
        return b''

    async def read(self) -> bytes:
        raise self._error
