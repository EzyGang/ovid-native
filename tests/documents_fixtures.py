import io
import zipfile
from pathlib import Path

from ovid_native.documents.extension import DocumentsExtension, documents_extension
from ovid_native.workspace.builder import WorkspaceSessionBuilder
from ovid_native.workspace.service import NativeWorkspaceSession


PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
WORD_NAMESPACE = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
SHEET_NAMESPACE = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
RELATIONSHIPS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PACKAGE_RELATIONSHIPS = 'http://schemas.openxmlformats.org/package/2006/relationships'
CONTENT_TYPES = (
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/></Types>'
)


def documents_session(root: Path) -> NativeWorkspaceSession:
    return WorkspaceSessionBuilder.native(root=root).with_extension(documents_extension).build()


def documents_extension_of(session: NativeWorkspaceSession) -> DocumentsExtension:
    return session.extension('ovid_native.documents', DocumentsExtension)


def pdf(pages: list[str]) -> bytes:
    """Build a PDF with one Helvetica text line on each page."""
    kids = ' '.join(f'{4 + index * 2} 0 R' for index in range(len(pages)))
    objects = [
        '<< /Type /Catalog /Pages 2 0 R >>',
        f'<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>',
        '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    for index, text in enumerate(pages):
        stream = f'BT /F1 12 Tf 72 720 Td ({text}) Tj ET'
        objects.append(
            '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] '
            f'/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + index * 2} 0 R >>'
        )
        objects.append(f'<< /Length {len(stream)} >>\nstream\n{stream}\nendstream')

    output = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f'{number} 0 obj\n{body}\nendobj\n'.encode()
    xref = len(output)
    output += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    output += ''.join(f'{offset:010} 00000 n \n' for offset in offsets).encode()
    output += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    return bytes(output)


def archive(entries: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as container:
        for name, contents in entries.items():
            container.writestr(name, contents)
    return buffer.getvalue()


def paragraph(text: str, style: str | None = None) -> str:
    properties = '' if style is None else f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>'
    return f'<w:p>{properties}<w:r><w:t>{text}</w:t></w:r></w:p>'


def docx(body: str) -> bytes:
    document = f'<w:document xmlns:w="{WORD_NAMESPACE}"><w:body>{body}</w:body></w:document>'
    return archive({'[Content_Types].xml': CONTENT_TYPES, 'word/document.xml': document})


def xlsx(sheet: str, rows: list[list[str]]) -> bytes:
    cells = ''.join(
        f'<row r="{row_number}">'
        + ''.join(
            f'<c r="{chr(65 + column)}{row_number}" t="inlineStr"><is><t>{value}</t></is></c>'
            for column, value in enumerate(row)
        )
        + '</row>'
        for row_number, row in enumerate(rows, start=1)
    )
    return archive(
        {
            '[Content_Types].xml': CONTENT_TYPES,
            '_rels/.rels': (
                f'<Relationships xmlns="{PACKAGE_RELATIONSHIPS}"><Relationship Id="rId1" '
                f'Type="{RELATIONSHIPS}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
            ),
            'xl/workbook.xml': (
                f'<workbook xmlns="{SHEET_NAMESPACE}" xmlns:r="{RELATIONSHIPS}"><sheets>'
                f'<sheet name="{sheet}" sheetId="1" r:id="rId1"/></sheets></workbook>'
            ),
            'xl/_rels/workbook.xml.rels': (
                f'<Relationships xmlns="{PACKAGE_RELATIONSHIPS}"><Relationship Id="rId1" '
                f'Type="{RELATIONSHIPS}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
            ),
            'xl/worksheets/sheet1.xml': (
                f'<worksheet xmlns="{SHEET_NAMESPACE}"><sheetData>{cells}</sheetData></worksheet>'
            ),
        }
    )
