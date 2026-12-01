class DocumentsError(Exception):
    pass


class DocumentsConfigurationError(DocumentsError):
    pass


class DocumentsPathError(DocumentsError):
    pass


class DocumentsReadError(DocumentsError):
    pass


class DocumentsFormatError(DocumentsError):
    pass


class DocumentsLimitError(DocumentsError):
    pass


class DocumentsCancelledError(DocumentsError):
    pass
