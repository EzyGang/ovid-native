use std::io::Cursor;

use zip::ZipArchive;

/// The document format that the content of a file shows.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum DocumentFormat {
    Pdf,
    Docx,
    Xlsx,
    Xls,
    Ods,
    Csv,
    Text,
    Image,
    Binary,
}

impl DocumentFormat {
    /// Detects the format from the content first and uses the file extension only for CSV.
    pub(crate) fn detect(path: &str, bytes: &[u8]) -> (Self, Option<&'static str>) {
        if bytes.starts_with(b"%PDF-") {
            return (Self::Pdf, Some("application/pdf"));
        }
        if bytes.starts_with(b"PK\x03\x04") {
            return Self::detect_archive(bytes);
        }
        if infer::doc::is_xls(bytes) {
            return (Self::Xls, Some("application/vnd.ms-excel"));
        }
        if let Some(kind) = infer::get(bytes) {
            let format = if kind.matcher_type() == infer::MatcherType::Image {
                Self::Image
            } else {
                Self::Binary
            };
            return (format, Some(kind.mime_type()));
        }
        if !is_text(bytes) {
            return (Self::Binary, None);
        }
        let extension = path.rsplit_once('.').map(|(_, extension)| extension);
        if extension
            .is_some_and(|value| matches!(value.to_ascii_lowercase().as_str(), "csv" | "tsv"))
        {
            return (Self::Csv, Some("text/csv"));
        }

        (Self::Text, Some("text/plain"))
    }

    pub(crate) fn name(self) -> &'static str {
        match self {
            Self::Pdf => "pdf",
            Self::Docx => "docx",
            Self::Xlsx => "xlsx",
            Self::Xls => "xls",
            Self::Ods => "ods",
            Self::Csv => "csv",
            Self::Text => "text",
            Self::Image => "image",
            Self::Binary => "binary",
        }
    }

    fn detect_archive(bytes: &[u8]) -> (Self, Option<&'static str>) {
        let Ok(archive) = ZipArchive::new(Cursor::new(bytes)) else {
            return (Self::Binary, Some("application/zip"));
        };
        let has = |name: &str| archive.index_for_name(name).is_some();
        if has("word/document.xml") {
            return (
                Self::Docx,
                Some("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            );
        }
        if has("xl/workbook.xml") {
            return (
                Self::Xlsx,
                Some("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            );
        }
        if infer::odf::is_ods(bytes) {
            return (
                Self::Ods,
                Some("application/vnd.oasis.opendocument.spreadsheet"),
            );
        }

        (Self::Binary, Some("application/zip"))
    }
}

/// Returns `true` for content with a byte order mark or without a NUL byte.
pub(crate) fn is_text(bytes: &[u8]) -> bool {
    encoding_rs::Encoding::for_bom(bytes).is_some() || !bytes.contains(&0)
}
