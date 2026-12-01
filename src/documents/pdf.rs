use ovid_native_core::WorkControl;
use pdf_inspector::PdfError;

use crate::documents::DocumentError;
use crate::documents::extract::ExtractedUnit;

/// Converts the pages `offset..offset + limit` of a PDF to Markdown.
///
/// Returns the page count of the document and one unit for each selected page.
pub(crate) fn extract_pdf(
    path: &str,
    bytes: &[u8],
    offset: usize,
    limit: usize,
    control: &WorkControl,
) -> Result<(usize, Vec<ExtractedUnit>), DocumentError> {
    let map_error = |error: PdfError| match error {
        PdfError::Encrypted => DocumentError::Format(format!("{path} is an encrypted PDF")),
        _ => DocumentError::Format(format!("{path} is not a readable PDF")),
    };
    let total = pdf_inspector::detect_pdf_mem(bytes)
        .map_err(map_error)?
        .page_count as usize;
    control.checkpoint()?;
    let start = offset.min(total);
    let pages = (start..start.saturating_add(limit).min(total))
        .filter_map(|page| u32::try_from(page).ok())
        .collect::<Vec<_>>();
    if pages.is_empty() {
        return Ok((total, Vec::new()));
    }

    let extraction =
        pdf_inspector::extract_pages_markdown_mem(bytes, Some(&pages)).map_err(map_error)?;
    control.checkpoint()?;

    Ok((
        total,
        extraction
            .pages
            .into_iter()
            .map(|page| ExtractedUnit {
                number: page.page as usize + 1,
                title: None,
                markdown: page.markdown.trim().to_owned(),
            })
            .collect(),
    ))
}
