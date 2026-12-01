use ovid_native_core::WorkControl;

use crate::documents::docx::extract_docx;
use crate::documents::pdf::extract_pdf;
use crate::documents::{DocumentError, DocumentFormat, DocumentsState};

/// One page of a PDF or one section of a DOCX document as Markdown.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct ExtractedUnit {
    /// The one-based page or section number.
    pub number: usize,
    pub title: Option<String>,
    pub markdown: String,
}

/// A bounded window of the pages or sections of a document.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct Extraction {
    pub path: String,
    pub format: DocumentFormat,
    pub mime_type: &'static str,
    pub total_units: usize,
    pub units: Vec<ExtractedUnit>,
    pub size: u64,
    pub data: Option<Vec<u8>>,
}

/// Extracts at most `limit` pages or sections from `offset`, within the page limit.
///
/// The result keeps the file bytes when the file has at most `max_data_bytes` bytes.
pub(crate) fn extract(
    state: &DocumentsState,
    path: &str,
    offset: usize,
    limit: usize,
    max_data_bytes: u64,
    control: &WorkControl,
) -> Result<Extraction, DocumentError> {
    let input = state.read_input(path, control)?;
    let (format, mime_type) = DocumentFormat::detect(&input.path, &input.bytes);
    let limit = limit.min(state.limits().max_pages);
    let (total_units, units) = match format {
        DocumentFormat::Pdf => extract_pdf(&input.path, &input.bytes, offset, limit, control)?,
        DocumentFormat::Docx => {
            let sections = extract_docx(&input.path, &input.bytes, state.limits(), control)?;
            (
                sections.len(),
                sections.into_iter().skip(offset).take(limit).collect(),
            )
        }
        other => {
            return Err(DocumentError::Format(format!(
                "{} is a {} file, and extract supports only PDF and DOCX",
                input.path,
                other.name()
            )));
        }
    };
    let size = input.bytes.len() as u64;

    Ok(Extraction {
        path: input.path,
        format,
        mime_type: mime_type.unwrap_or_default(),
        total_units,
        units,
        size,
        data: (size <= max_data_bytes).then_some(input.bytes),
    })
}
