use std::io::{Cursor, Read};

use ovid_native_core::WorkControl;
use zip::CompressionMethod::{Deflated, Stored};
use zip::ZipArchive;

use crate::documents::DocumentError;

type Archive<'a> = ZipArchive<Cursor<&'a [u8]>>;

/// Opens a ZIP container and checks that its declared uncompressed size is within `max_size`.
pub(crate) fn open_archive<'a>(
    path: &str,
    bytes: &'a [u8],
    max_size: u64,
) -> Result<Archive<'a>, DocumentError> {
    let mut archive = ZipArchive::new(Cursor::new(bytes))
        .map_err(|_| DocumentError::Format(format!("{path} is not a valid ZIP container")))?;
    let mut declared = 0_u64;
    for index in 0..archive.len() {
        let entry = archive
            .by_index_raw(index)
            .map_err(|_| DocumentError::Format(format!("{path} has a corrupt ZIP entry")))?;
        declared = declared.saturating_add(entry.size());
    }
    if declared > max_size {
        return Err(decompressed_limit(path, max_size));
    }

    Ok(archive)
}

/// Reads one ZIP entry within `max_size` decompressed bytes and checks `control` per chunk.
///
/// Only stored and deflated entries are supported.
pub(crate) fn read_entry(
    archive: &mut Archive<'_>,
    path: &str,
    name: &str,
    max_size: u64,
    control: &WorkControl,
) -> Result<Vec<u8>, DocumentError> {
    let corrupt = || DocumentError::Format(format!("{path} entry {name} is corrupt"));
    let index = archive
        .index_for_name(name)
        .ok_or_else(|| DocumentError::Format(format!("{path} has no {name} entry")))?;
    let method = archive
        .by_index_raw(index)
        .map_err(|_| corrupt())?
        .compression();
    if !matches!(method, Stored | Deflated) {
        return Err(DocumentError::Format(format!(
            "{path} entry {name} uses the unsupported compression method {method}"
        )));
    }

    let entry = archive.by_index(index).map_err(|_| corrupt())?;
    let mut reader = entry.take(max_size.saturating_add(1));
    let mut contents = Vec::new();
    let mut chunk = vec![0_u8; 64 * 1024];
    loop {
        control.checkpoint()?;
        let read = reader.read(&mut chunk).map_err(|_| corrupt())?;
        if read == 0 {
            break;
        }
        contents.extend_from_slice(&chunk[..read]);
        if contents.len() as u64 > max_size {
            return Err(decompressed_limit(path, max_size));
        }
    }

    Ok(contents)
}

fn decompressed_limit(path: &str, max_size: u64) -> DocumentError {
    DocumentError::Limit(format!(
        "{path} expands beyond the max_decompressed_bytes limit of {max_size} bytes"
    ))
}
