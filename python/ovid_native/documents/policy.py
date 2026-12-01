import asyncio
import base64
import hashlib
import mimetypes
import threading
from dataclasses import dataclass
from pathlib import Path

from ovid_core.messages.content import BinaryContent

from ovid_native.documents.errors import DocumentReadError
from ovid_native.documents.models import DocumentLimits, ReaderOperation
from ovid_native.documents.readers import DocumentReader, DocumentReaders
from ovid_native.workspace.errors import WorkspacePathError


@dataclass(frozen=True, slots=True)
class DocumentFile:
    path: str
    absolute: Path
    size: int
    mime_type: str | None


class DocumentPolicy:
    """The shared rules of the document tools: path containment, input caps, reader choice and returned files."""

    def __init__(self, *, root: Path, readers: DocumentReaders, limits: DocumentLimits) -> None:
        self.root = root
        self.readers = readers
        self.limits = limits
        # A `MimeTypes` instance holds only the built-in Python table, so the guess is the same on every host.
        self._mime_types = mimetypes.MimeTypes()

    async def open(self, path: str) -> DocumentFile:
        return await asyncio.to_thread(self._open, path)

    def readers_for(self, document: DocumentFile) -> tuple[DocumentReader, ...]:
        return self.readers.for_file(document.mime_type, document.absolute.suffix)

    def reader(self, document: DocumentFile, operation: ReaderOperation) -> DocumentReader:
        """Select the reader for one operation and apply the input cap before the reader runs."""
        reader = next((reader for reader in self.readers_for(document) if operation in reader.operations), None)
        if reader is None:
            mime_type = document.mime_type or 'unknown'
            raise DocumentReadError('unsupported', f'no document reader can {operation} this format ({mime_type})')
        if document.size > self.limits.max_input_bytes:
            raise DocumentReadError(
                'too_large',
                f'the file has {document.size} bytes, more than max_input_bytes={self.limits.max_input_bytes}',
            )

        return reader

    async def sha256(self, document: DocumentFile) -> str | None:
        """Hash the file in chunks, or return `None` when the file is larger than the input cap.

        A worker thread reads the chunks. It stops at the next chunk when the call is cancelled.
        """
        if document.size > self.limits.max_input_bytes:
            return None

        stop = threading.Event()
        try:
            return await asyncio.to_thread(self._sha256, document.absolute, stop)
        finally:
            stop.set()

    async def original(self, document: DocumentFile) -> tuple[tuple[BinaryContent, ...], str]:
        """Return the original file and a notice, or only a notice when the file is larger than the file cap."""
        if document.size > self.limits.max_file_bytes:
            return (), (
                f'[The original file is not returned. It has {document.size} bytes, '
                f'more than max_file_bytes={self.limits.max_file_bytes}.]'
            )

        data = await asyncio.to_thread(document.absolute.read_bytes)
        media_type = document.mime_type or 'application/octet-stream'
        return (BinaryContent(data=base64.b64encode(data), media_type=media_type),), '[The original file is returned.]'

    def _open(self, path: str) -> DocumentFile:
        root = self.root.resolve()
        target = (root / path).resolve()
        if not target.is_relative_to(root):
            raise WorkspacePathError(f'Document path is outside the workspace: {path}')
        if not target.is_file():
            raise WorkspacePathError(f'Document path does not identify a file: {path}')

        with target.open('rb') as stream:
            head = stream.read(8)
            size = stream.seek(0, 2)
        signatures = (
            (b'%PDF-', 'application/pdf'),
            (b'\x89PNG\r\n\x1a\n', 'image/png'),
            (b'\xff\xd8\xff', 'image/jpeg'),
            (b'GIF8', 'image/gif'),
            (b'PK\x03\x04', 'application/zip'),
            (b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1', 'application/x-ole-storage'),
        )
        sniffed = next((mime_type for signature, mime_type in signatures if head.startswith(signature)), None)

        return DocumentFile(
            path=target.relative_to(root).as_posix(),
            absolute=target,
            size=size,
            mime_type=self._mime_types.guess_file_type(target)[0] or sniffed,
        )

    def _sha256(self, path: Path, stop: threading.Event) -> str | None:
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            while chunk := stream.read(1024 * 1024):
                if stop.is_set():
                    return None
                digest.update(chunk)

        return digest.hexdigest()
