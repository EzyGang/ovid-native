from collections.abc import Callable

from ovid_native import _native
from ovid_native.documents.errors import (
    DocumentsCancelledError,
    DocumentsConfigurationError,
    DocumentsError,
    DocumentsFormatError,
    DocumentsLimitError,
    DocumentsPathError,
    DocumentsReadError,
)
from ovid_native.documents.models import (
    DecodedDocumentText,
    DocumentBytes,
    DocumentBytesRequest,
    DocumentDecodeRequest,
    DocumentEncoding,
    DocumentExtraction,
    DocumentExtractRequest,
    DocumentInspection,
    DocumentInspectRequest,
    DocumentLimits,
    DocumentTable,
    DocumentTableRequest,
    DocumentUnit,
)
from ovid_native.execution import NativeErrorTranslator, run_native_translated
from ovid_native.workspace.errors import WorkspaceClosedError


_ERROR_TRANSLATOR = NativeErrorTranslator[DocumentsError | WorkspaceClosedError](
    {
        _native.NativeDocumentsConfigurationError: DocumentsConfigurationError,
        _native.NativeDocumentsPathError: DocumentsPathError,
        _native.NativeDocumentsReadError: DocumentsReadError,
        _native.NativeDocumentsFormatError: DocumentsFormatError,
        _native.NativeDocumentsLimitError: DocumentsLimitError,
        _native.NativeDocumentsCancelledError: DocumentsCancelledError,
        _native.NativeDocumentsClosedError: WorkspaceClosedError,
    }
)


class DocumentsEngine:
    """Bounded, read-only and cancellable reads of binary, encoded, document and table files."""

    def __init__(self, workspace: _native.NativeWorkspace, *, limits: DocumentLimits | None = None) -> None:
        self.limits = limits if limits is not None else DocumentLimits()
        self._native = _native.documents_create(
            workspace,
            (
                self.limits.max_input_bytes,
                self.limits.max_pages,
                self.limits.max_rows,
                self.limits.max_columns,
                self.limits.max_decompressed_bytes,
                self.limits.max_text_chars,
            ),
        )
        self._closed = False

    async def inspect(self, request: DocumentInspectRequest) -> DocumentInspection:
        native = await self._call(
            lambda cancellation: _native.documents_inspect(
                self._native, request.path, request.max_data_bytes, cancellation
            )
        )
        return DocumentInspection(
            path=native.path,
            size=native.size,
            sha256=native.sha256,
            format=native.format,
            mime_type=native.mime_type,
            encoding=None
            if native.encoding is None
            else DocumentEncoding(name=native.encoding[0], source=native.encoding[1]),
            data=native.data,
        )

    async def read_bytes(self, request: DocumentBytesRequest) -> DocumentBytes:
        """Read one byte range. The length is at most `DocumentLimits.max_read_bytes`."""
        window = (request.offset, min(request.length, self.limits.max_read_bytes))
        native = await self._call(
            lambda cancellation: _native.documents_read_bytes(self._native, request.path, window, cancellation)
        )
        return DocumentBytes(path=native.path, offset=native.offset, data=native.data, total_bytes=native.total_bytes)

    async def decode_text(self, request: DocumentDecodeRequest) -> DecodedDocumentText:
        """Decode a file with the encoding label, or with the BOM, UTF-8 or the detected encoding."""
        native = await self._call(
            lambda cancellation: _native.documents_decode_text(
                self._native, request.path, request.encoding, cancellation
            )
        )
        return DecodedDocumentText(
            path=native.path,
            encoding=DocumentEncoding(name=native.encoding, source=native.source),
            text=native.text,
            truncated=native.truncated,
            malformed=native.malformed,
        )

    async def extract(self, request: DocumentExtractRequest) -> DocumentExtraction:
        """Convert PDF pages or DOCX sections to Markdown. The page limit bounds `limit`."""
        native = await self._call(
            lambda cancellation: _native.documents_extract(
                self._native, request.path, (request.offset, request.limit), request.max_data_bytes, cancellation
            )
        )
        return DocumentExtraction(
            path=native.path,
            format=native.format,
            mime_type=native.mime_type,
            offset=request.offset,
            total_units=native.total_units,
            units=tuple(
                DocumentUnit(number=number, title=title, markdown=text) for number, title, text in native.units
            ),
            size=native.size,
            data=native.data,
        )

    async def read_table(self, request: DocumentTableRequest) -> DocumentTable:
        """Read the header and a row window of an XLSX, XLS, ODS or CSV file within the row and column limits."""
        native = await self._call(
            lambda cancellation: _native.documents_read_table(
                self._native, request.path, request.sheet, (request.offset, request.limit), cancellation
            )
        )
        return DocumentTable(
            path=native.path,
            format=native.format,
            sheets=tuple(native.sheets),
            sheet=native.sheet,
            encoding=native.encoding,
            header=tuple(native.header),
            rows=tuple(tuple(row) for row in native.rows),
            offset=native.offset,
            total_rows=native.total_rows,
            total_columns=native.total_columns,
            columns_truncated=native.columns_truncated,
        )

    def close(self) -> None:
        self._closed = True

    async def _call[Result](self, operation: Callable[[_native.NativeWorkspaceCancellation], Result]) -> Result:
        if self._closed:
            raise WorkspaceClosedError('Documents engine is closed')
        cancellation = _native.NativeWorkspaceCancellation()
        return await run_native_translated(
            lambda: operation(cancellation),
            translator=_ERROR_TRANSLATOR,
            cancellation=cancellation,
        )
