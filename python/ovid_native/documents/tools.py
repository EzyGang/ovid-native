import base64
from abc import abstractmethod
from typing import Unpack

from ovid_core.messages.content import BinaryContent
from ovid_core.tools.base import ToolExecutionContext, ToolPresentation
from ovid_core.tools.models import ToolEffect, ToolResult

from ovid_native.documents.engine import DocumentsEngine
from ovid_native.documents.errors import DocumentsFormatError, DocumentsLimitError
from ovid_native.documents.models import (
    DocumentExtractRequest,
    DocumentInspectRequest,
    DocumentPathArgs,
    DocumentTableRequest,
    ExtractToolArgs,
)
from ovid_native.workspace.toolsets import ToolText, WorkspaceTool


DOCUMENTS_TOOL_INSTRUCTIONS = (
    'Use inspect_file to learn the size, type and text encoding of a workspace file. Use extract_document for PDF '
    'pages and DOCX sections as Markdown, and read_table for XLSX, XLS, ODS and CSV rows. These reads never authorize '
    'edits. Use the returned offset to continue a truncated result.'
)


class _DocumentsTool[Deps, Args: DocumentPathArgs](WorkspaceTool[Deps, Args, ToolResult]):
    result_type = ToolResult
    effect = ToolEffect(kind='read', replay='safe')
    timeout_seconds = 30.0

    def __init__(self, *, engine: DocumentsEngine, **text: Unpack[ToolText]) -> None:
        super().__init__(**text)
        self._engine = engine

    async def execute(self, context: ToolExecutionContext[Deps], arguments: Args) -> ToolResult:
        del context
        try:
            return await self._read(arguments)
        except (DocumentsFormatError, DocumentsLimitError) as error:
            return ToolResult(
                content=f'Document read failed: {error}',
                metadata={'status': 'error', 'path': arguments.path, 'error_type': type(error).__name__},
            )

    @abstractmethod
    async def _read(self, arguments: Args) -> ToolResult: ...


class InspectTool[Deps](_DocumentsTool[Deps, DocumentPathArgs]):
    id = 'ovid_native.documents.inspect'
    description = (
        'Show the size, SHA-256 digest, detected type and text encoding of a workspace file. An image file within the '
        'file limit is attached for viewing.'
    )
    presentation = ToolPresentation(wire_name='inspect_file')
    args_type = DocumentPathArgs

    async def _read(self, arguments: DocumentPathArgs) -> ToolResult:
        max_file_bytes = self._engine.limits.max_file_bytes
        inspection = await self._engine.inspect(
            DocumentInspectRequest(path=arguments.path, max_data_bytes=max_file_bytes)
        )
        kind = inspection.format if inspection.mime_type is None else f'{inspection.format} ({inspection.mime_type})'
        lines = [
            f'path: {inspection.path}',
            f'size: {inspection.size} bytes',
            f'sha256: {inspection.sha256}',
            f'type: {kind}',
        ]
        if inspection.encoding is not None:
            lines.append(f'encoding: {inspection.encoding.name} ({inspection.encoding.source})')
        files: tuple[BinaryContent, ...] = ()
        if inspection.format == 'image' and inspection.mime_type is not None:
            files, notice = _attach('image', inspection.data, inspection.mime_type, max_file_bytes)
            lines.append(notice)

        return ToolResult(
            content='\n'.join(lines),
            metadata={
                'status': 'ok',
                'path': inspection.path,
                'size': inspection.size,
                'sha256': inspection.sha256,
                'format': inspection.format,
                'mime_type': inspection.mime_type,
            },
            files=files,
        )


class ExtractTool[Deps](_DocumentsTool[Deps, ExtractToolArgs]):
    id = 'ovid_native.documents.extract'
    description = (
        'Convert PDF pages or DOCX sections of a workspace file to Markdown. Select pages or sections with offset '
        'and limit. Set include_original to also attach the original file.'
    )
    presentation = ToolPresentation(wire_name='extract_document')
    args_type = ExtractToolArgs

    async def _read(self, arguments: ExtractToolArgs) -> ToolResult:
        max_file_bytes = self._engine.limits.max_file_bytes
        extraction = await self._engine.extract(
            DocumentExtractRequest(
                path=arguments.path,
                offset=arguments.offset,
                limit=arguments.limit,
                max_data_bytes=max_file_bytes if arguments.include_original else 0,
            )
        )
        unit_name = 'Page' if extraction.format == 'pdf' else 'Section'
        sections = [
            f'## {unit_name} {unit.number}\n\n{unit.markdown or "[no extractable text]"}' for unit in extraction.units
        ]
        end = extraction.offset + len(extraction.units)
        if end < extraction.total_units:
            sections.append(
                f'[{len(extraction.units)} of {extraction.total_units} {unit_name.lower()}s shown, max_pages '
                f'limit {self._engine.limits.max_pages}; continue with offset={end}]'
            )
        files: tuple[BinaryContent, ...] = ()
        if arguments.include_original:
            files, notice = _attach('original', extraction.data, extraction.mime_type, max_file_bytes)
            sections.append(notice)

        return ToolResult(
            content='\n\n'.join(sections)
            or f'[{extraction.path} has no pages or sections after offset={extraction.offset}]',
            metadata={
                'status': 'ok',
                'path': extraction.path,
                'format': extraction.format,
                'offset': extraction.offset,
                'returned_units': len(extraction.units),
                'total_units': extraction.total_units,
            },
            files=files,
        )


class ReadTableTool[Deps](_DocumentsTool[Deps, DocumentTableRequest]):
    id = 'ovid_native.documents.read_table'
    description = (
        'Read the header row and a window of data rows from an XLSX, XLS, ODS or CSV workspace file. Select a sheet '
        'by name, and continue with offset.'
    )
    presentation = ToolPresentation(wire_name='read_table')
    args_type = DocumentTableRequest

    async def _read(self, arguments: DocumentTableRequest) -> ToolResult:
        table = await self._engine.read_table(arguments)
        limits = self._engine.limits
        lines = [f'path: {table.path} ({table.format})']
        if table.sheet is not None:
            lines.append(f'sheet: {table.sheet} (sheets: {", ".join(table.sheets)})')
        if table.encoding is not None:
            lines.append(f'encoding: {table.encoding}')
        width = max(len(table.header), 1)
        lines.extend(('', _row(table.header, width), f'|{" --- |" * width}'))
        lines.extend(_row(row, width) for row in table.rows)
        end = table.offset + len(table.rows)
        if end < table.total_rows:
            lines.append(
                f'[{len(table.rows)} of {table.total_rows} data rows shown, max_rows limit {limits.max_rows}; '
                f'continue with offset={end}]'
            )
        if table.columns_truncated:
            lines.append(f'[{table.total_columns} columns, only the first {limits.max_columns} shown (max_columns)]')

        return ToolResult(
            content='\n'.join(lines),
            metadata={
                'status': 'ok',
                'path': table.path,
                'format': table.format,
                'sheet': table.sheet,
                'offset': table.offset,
                'returned_rows': len(table.rows),
                'total_rows': table.total_rows,
                'total_columns': table.total_columns,
            },
        )


def _attach(
    label: str,
    data: bytes | None,
    media_type: str,
    max_file_bytes: int,
) -> tuple[tuple[BinaryContent, ...], str]:
    if data is None:
        return (), f'[{label} not attached: it is larger than the max_file_bytes limit of {max_file_bytes}]'

    return (BinaryContent(data=base64.b64encode(data), media_type=media_type),), f'[{label} attached]'


def _row(cells: tuple[str, ...], width: int) -> str:
    padded = [*cells, *([''] * (width - len(cells)))]
    return f'| {" | ".join(cell.replace("|", "\\|").replace("\n", " ") for cell in padded)} |'
