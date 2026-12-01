from typing import Literal


type DocumentReadErrorKind = Literal['unsupported', 'damaged', 'encrypted', 'too_large']


class DocumentReadError(Exception):
    """An expected document read failure. The document tools show it as diagnostic text in a successful result."""

    def __init__(self, kind: DocumentReadErrorKind, detail: str | None = None) -> None:
        super().__init__(detail or f'the document is {kind.replace("_", " ")}')
        self.kind: DocumentReadErrorKind = kind
