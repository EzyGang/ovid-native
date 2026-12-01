from typing import Literal

from ovid_core.models import BaseModel
from pydantic import Field, NonNegativeInt, PositiveInt


type ReaderOperation = Literal['extract', 'table']


class DocumentLimits(BaseModel):
    """The caps of the document tools. Readers get these caps and must not return more."""

    max_input_bytes: PositiveInt = 64 * 1024 * 1024
    max_pages: PositiveInt = 50
    max_rows: PositiveInt = 500
    max_columns: PositiveInt = 100
    max_file_bytes: NonNegativeInt = 5_000_000


class ExtractRequest(BaseModel):
    offset: NonNegativeInt = 0
    limit: PositiveInt


class TableRequest(BaseModel):
    sheet: str | None = Field(default=None, min_length=1)
    offset: NonNegativeInt = 0
    limit: PositiveInt
    column_offset: NonNegativeInt = 0
    column_limit: PositiveInt


class DocumentSection(BaseModel):
    title: str | None = None
    markdown: str


class DocumentText(BaseModel):
    """Markdown pages or sections from `offset`. `total` is the number of pages or sections in the document."""

    unit: Literal['page', 'section'] = 'page'
    offset: NonNegativeInt
    total: NonNegativeInt
    sections: tuple[DocumentSection, ...]
    truncated: bool = Field(default=False, description='The reader shortened the text of a returned page or section.')


class TableWindow(BaseModel):
    """A window of data rows from `offset` and of columns from `column_offset`. The header is not a data row."""

    sheets: tuple[str, ...] = ()
    sheet: str | None = None
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    offset: NonNegativeInt
    column_offset: NonNegativeInt = 0
    total_rows: NonNegativeInt
    total_columns: NonNegativeInt
    truncated: bool = Field(default=False, description='The reader shortened the text of a returned cell.')


class DocumentPathArgs(BaseModel):
    path: str = Field(min_length=1, description='Workspace-relative file path.')


class ExtractDocumentArgs(DocumentPathArgs):
    offset: NonNegativeInt = Field(default=0, description='Zero-based index of the first page or section.')
    limit: PositiveInt | None = Field(
        default=None,
        description='Maximum number of pages or sections. The page cap of the tool also applies.',
    )
    include_original: bool = Field(
        default=False,
        description='Also return the original file when it is not larger than the file cap of the tool.',
    )


class ReadTableArgs(DocumentPathArgs):
    sheet: str | None = Field(default=None, min_length=1, description='Sheet name. Omit it to read the first sheet.')
    offset: NonNegativeInt = Field(default=0, description='Zero-based index of the first data row after the header.')
    limit: PositiveInt | None = Field(
        default=None,
        description='Maximum number of data rows. The row cap of the tool also applies.',
    )
    column_offset: NonNegativeInt = Field(default=0, description='Zero-based index of the first column.')
    column_limit: PositiveInt | None = Field(
        default=None,
        description='Maximum number of columns. The column cap of the tool also applies.',
    )
