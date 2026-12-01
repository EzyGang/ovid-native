use std::io::{Read, Seek, SeekFrom};

use ovid_native_core::{WorkControl, sha256};

use crate::documents::encoding::DetectedEncoding;
use crate::documents::{DocumentError, DocumentFormat, DocumentsState, EncodingSource};

/// The size, digest and detected type of one file.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct Inspection {
    pub path: String,
    pub size: u64,
    pub sha256: String,
    pub format: DocumentFormat,
    pub mime_type: Option<&'static str>,
    pub encoding: Option<(&'static str, EncodingSource)>,
    pub data: Option<Vec<u8>>,
}

/// One bounded byte range of a file.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct ByteRange {
    pub path: String,
    pub offset: u64,
    pub data: Vec<u8>,
    pub total_bytes: u64,
}

/// Inspects a contained file. The result keeps the file bytes when the file has at most
/// `max_data_bytes` bytes.
pub(crate) fn inspect(
    state: &DocumentsState,
    path: &str,
    max_data_bytes: u64,
    control: &WorkControl,
) -> Result<Inspection, DocumentError> {
    let input = state.read_input(path, control)?;
    let (format, mime_type) = DocumentFormat::detect(&input.path, &input.bytes);
    let encoding = if matches!(format, DocumentFormat::Text | DocumentFormat::Csv) {
        let detected = DetectedEncoding::detect(&input.bytes, control)?;
        Some((detected.encoding.name(), detected.source))
    } else {
        None
    };
    control.checkpoint()?;
    let size = input.bytes.len() as u64;

    Ok(Inspection {
        path: input.path,
        size,
        sha256: sha256(&input.bytes),
        format,
        mime_type,
        encoding,
        data: (size <= max_data_bytes).then_some(input.bytes),
    })
}

/// Reads at most `length` bytes from `offset`. The length is also bounded by the input limit.
pub(crate) fn read_bytes(
    state: &DocumentsState,
    path: &str,
    offset: u64,
    length: u64,
    control: &WorkControl,
) -> Result<ByteRange, DocumentError> {
    control.checkpoint()?;
    let (path, mut file, total_bytes) = state.open(path)?;
    let start = offset.min(total_bytes);
    let length = length
        .min(state.limits().max_input_bytes)
        .min(total_bytes - start);
    file.seek(SeekFrom::Start(start))
        .map_err(|error| DocumentError::Read(format!("cannot read {path}: {}", error.kind())))?;
    let mut data = Vec::with_capacity(usize::try_from(length).unwrap_or_default());
    file.take(length)
        .read_to_end(&mut data)
        .map_err(|error| DocumentError::Read(format!("cannot read {path}: {}", error.kind())))?;
    control.checkpoint()?;

    Ok(ByteRange {
        path,
        offset: start,
        data,
        total_bytes,
    })
}
