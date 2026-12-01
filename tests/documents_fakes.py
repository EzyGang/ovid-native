import asyncio
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from ovid_core.services import AgentServices
from ovid_core.tools.base import BaseTool, ToolExecutionContext
from ovid_core.tools.models import ToolResult

from ovid_native.documents import (
    DocumentLimits,
    DocumentsCapability,
    DocumentSection,
    DocumentText,
    ExtractRequest,
    ReaderOperation,
    TableRequest,
    TableWindow,
)
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.service import NativeWorkspaceSession, workspace_binding


class FakeReader:
    """A document reader that serves generated pages and a generated grid of cells."""

    def __init__(
        self,
        *,
        reader_id: str = 'acme.reader',
        formats: frozenset[str] = frozenset({'text/plain', '.txt'}),
        operations: frozenset[ReaderOperation] = frozenset({'extract', 'table'}),
        pages: int = 5,
        rows: int = 7,
        columns: int = 4,
        error: Exception | None = None,
        greedy: bool = False,
    ) -> None:
        self.id = reader_id
        self.formats = formats
        self.operations = operations
        self.pages = pages
        self.rows = rows
        self.columns = columns
        self.error = error
        self.greedy = greedy
        self.calls: list[tuple[Path, ExtractRequest | TableRequest, DocumentLimits]] = []
        self.closed = False

    async def extract(self, path: Path, request: ExtractRequest, limits: DocumentLimits) -> DocumentText:
        self.calls.append((path, request, limits))
        if self.error is not None:
            raise self.error
        end = self.pages if self.greedy else request.offset + request.limit
        return DocumentText(
            offset=request.offset,
            total=self.pages,
            sections=tuple(
                DocumentSection(title='Intro' if number == 0 else None, markdown=f'page {number + 1}')
                for number in range(request.offset, min(end, self.pages))
            ),
        )

    async def read_table(self, path: Path, request: TableRequest, limits: DocumentLimits) -> TableWindow:
        self.calls.append((path, request, limits))
        if self.error is not None:
            raise self.error
        row_end = self.rows if self.greedy else request.offset + request.limit
        column_end = self.columns if self.greedy else request.column_offset + request.column_limit
        columns = range(request.column_offset, min(column_end, self.columns))
        return TableWindow(
            header=tuple(f'c{column}' for column in columns),
            rows=tuple(
                tuple(f'r{row}c{column}' for column in columns)
                for row in range(request.offset, min(row_end, self.rows))
            ),
            offset=request.offset,
            column_offset=request.column_offset,
            total_rows=self.rows,
            total_columns=self.columns,
        )

    async def close(self) -> None:
        self.closed = True


class SlowReader(FakeReader):
    def __init__(self) -> None:
        super().__init__(reader_id='acme.slow_reader')
        self.started = asyncio.Event()
        self.cancelled = False

    async def extract(self, path: Path, request: ExtractRequest, limits: DocumentLimits) -> DocumentText:
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return await super().extract(path, request, limits)


def document_tools(
    session: WorkspaceSession,
    *,
    prefer: Mapping[str, str] | None = None,
    limits: DocumentLimits | None = None,
) -> dict[str, BaseTool[None, Any, ToolResult]]:
    capability = DocumentsCapability[None](prefer=prefer or {}, limits=limits or DocumentLimits())
    bound = capability.bind(AgentServices((workspace_binding(session),)))
    return {str(tool.presentation.wire_name): tool for tool in bound.contributions.tools}


async def call(
    tools: dict[str, BaseTool[None, Any, ToolResult]], name: str, **arguments: str | int | bool
) -> ToolResult:
    tool = tools[name]
    return await tool.execute(cast('ToolExecutionContext[None]', None), tool.args_type(**arguments))


def reader_session(root: Path, reader: FakeReader) -> NativeWorkspaceSession:
    return WorkspaceSessionBuilder.native(root=root).with_extension(lambda _: reader).build()
