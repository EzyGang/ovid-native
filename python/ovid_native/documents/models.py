from ovid_core.models import BaseModel
from pydantic import Field, NonNegativeInt, PositiveInt


class DocumentLimits(BaseModel):
    """The bounds of every documents operation. Page, row and column limits truncate a result."""

    max_input_bytes: PositiveInt = 64 * 1024 * 1024
    max_pages: PositiveInt = 50
    max_rows: PositiveInt = 500
    max_columns: PositiveInt = 100
    max_decompressed_bytes: PositiveInt = 64 * 1024 * 1024
    max_text_chars: PositiveInt = 1_000_000
    max_read_bytes: PositiveInt = 1024 * 1024
    max_file_bytes: NonNegativeInt = 5_000_000


class DocumentInspectRequest(BaseModel):
    path: str = Field(min_length=1)
    max_data_bytes: int = Field(default=0, ge=0)


class DocumentEncoding(BaseModel):
    name: str
    source: str


class DocumentInspection(BaseModel):
    path: str
    size: int
    sha256: str
    format: str
    mime_type: str | None
    encoding: DocumentEncoding | None
    data: bytes | None = Field(default=None, repr=False)


class DocumentBytesRequest(BaseModel):
    path: str = Field(min_length=1)
    offset: int = Field(default=0, ge=0)
    length: int = Field(ge=1)


class DocumentBytes(BaseModel):
    path: str
    offset: int
    data: bytes = Field(repr=False)
    total_bytes: int


class DocumentDecodeRequest(BaseModel):
    path: str = Field(min_length=1)
    encoding: str | None = Field(default=None, min_length=1)


class DecodedDocumentText(BaseModel):
    path: str
    encoding: DocumentEncoding
    text: str
    truncated: bool = Field(description='The text stops at the max_text_chars limit.')
    malformed: bool = Field(description='The decoder replaced invalid input with U+FFFD.')


class DocumentExtractRequest(BaseModel):
    path: str = Field(min_length=1)
    offset: int = Field(default=0, ge=0, description='Zero-based index of the first page or section.')
    limit: int = Field(default=20, ge=1, description='Maximum number of pages or sections.')
    max_data_bytes: int = Field(default=0, ge=0)


class DocumentUnit(BaseModel):
    number: int
    title: str | None
    markdown: str


class DocumentExtraction(BaseModel):
    path: str
    format: str
    mime_type: str
    offset: int
    total_units: int
    units: tuple[DocumentUnit, ...]
    size: int
    data: bytes | None = Field(default=None, repr=False)


class DocumentPathArgs(BaseModel):
    path: str = Field(min_length=1, description='Workspace-relative file path.')


class DocumentTableRequest(DocumentPathArgs):
    sheet: str | None = Field(default=None, min_length=1)
    offset: int = Field(default=0, ge=0, description='Zero-based index of the first data row after the header.')
    limit: int = Field(default=100, ge=1, description='Maximum number of data rows.')


class DocumentTable(BaseModel):
    path: str
    format: str
    sheets: tuple[str, ...]
    sheet: str | None
    encoding: str | None
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    offset: int
    total_rows: int
    total_columns: int
    columns_truncated: bool


class ExtractToolArgs(DocumentPathArgs):
    offset: int = Field(default=0, ge=0, description='Zero-based index of the first page or section.')
    limit: int = Field(default=20, ge=1, description='Maximum number of pages or sections.')
    include_original: bool = Field(default=False, description='Also attach the original file.')
