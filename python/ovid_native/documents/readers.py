from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, Self, runtime_checkable

from ovid_native.documents.models import (
    DocumentLimits,
    DocumentText,
    ExtractRequest,
    ReaderOperation,
    TableRequest,
    TableWindow,
)
from ovid_native.workspace.errors import WorkspaceConfigurationError
from ovid_native.workspace.extensions import WorkspaceExtension
from ovid_native.workspace.models import WorkspaceSession


@runtime_checkable
class DocumentReader(WorkspaceExtension, Protocol):
    """A workspace extension that reads document formats.

    `formats` holds MIME types and file extensions, for example `application/pdf` and `.pdf`. The reader gets
    an absolute path inside the workspace root and owns the cancellation of its work. It raises `DocumentReadError` for
    expected read failures.
    """

    @property
    def formats(self) -> frozenset[str]: ...

    @property
    def operations(self) -> frozenset[ReaderOperation]: ...

    async def extract(self, path: Path, request: ExtractRequest, limits: DocumentLimits) -> DocumentText: ...

    async def read_table(self, path: Path, request: TableRequest, limits: DocumentLimits) -> TableWindow: ...


class DocumentReaders:
    """The document reader for each format among the extensions of one workspace session."""

    def __init__(self, by_format: Mapping[str, DocumentReader]) -> None:
        self._by_format = dict(by_format)

    @classmethod
    def discover(cls, session: WorkspaceSession, prefer: Mapping[str, str]) -> Self:
        """Find the readers. Two readers of one format are an error unless `prefer` maps the format to one of them."""
        operations = {operation.value for operation in session.operations}
        candidates: dict[str, list[DocumentReader]] = {}
        for extension_id in sorted(session.features - operations):
            extension = session.extension(extension_id, object)
            if isinstance(extension, DocumentReader):
                for document_format in extension.formats:
                    candidates.setdefault(document_format.lower(), []).append(extension)

        preferred = {document_format.lower(): reader_id for document_format, reader_id in prefer.items()}
        unknown = sorted(
            f'{document_format}={reader_id}'
            for document_format, reader_id in preferred.items()
            if reader_id not in {reader.id for reader in candidates.get(document_format, ())}
        )
        if unknown:
            raise WorkspaceConfigurationError(f'Document reader preference names no reader of its format: {unknown}')

        selected: dict[str, DocumentReader] = {}
        for document_format, readers in candidates.items():
            choice = preferred.get(document_format)
            if choice is None and len(readers) > 1:
                names = ', '.join(reader.id for reader in readers)
                raise WorkspaceConfigurationError(
                    f'Document readers {names} all read {document_format}. Set prefer to select one of them.'
                )
            selected[document_format] = next(reader for reader in readers if choice in (None, reader.id))

        return cls(selected)

    def for_file(self, mime_type: str | None, suffix: str) -> tuple[DocumentReader, ...]:
        """Return the reader of the MIME type, then the reader of the file extension, without duplicates."""
        found = (self._by_format.get(key) for key in (mime_type, suffix.lower()) if key)
        return tuple({id(reader): reader for reader in found if reader is not None}.values())
