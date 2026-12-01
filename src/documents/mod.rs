mod archive;
mod docx;
mod encoding;
mod extract;
mod format;
mod inspect;
mod pdf;
pub(crate) mod python;
mod table;
#[cfg(test)]
mod test_fixtures;
#[cfg(test)]
mod tests;
#[cfg(test)]
mod tests_extract;
#[cfg(test)]
mod tests_table;

use std::fs::File;
use std::io::Read;

use ovid_native_core::{
    WorkControl, WorkStopped, Workspace, WorkspaceError, normalize_relative, resolve_contained_file,
};

pub(crate) use encoding::{DecodedText, EncodingSource, decode_text};
pub(crate) use extract::{Extraction, extract};
pub(crate) use format::DocumentFormat;
pub(crate) use inspect::{ByteRange, Inspection, inspect, read_bytes};
pub(crate) use table::{Table, read_table};

/// The bounds that every documents operation applies.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) struct DocumentLimits {
    pub max_input_bytes: u64,
    pub max_pages: usize,
    pub max_rows: usize,
    pub max_columns: usize,
    pub max_decompressed_bytes: u64,
    pub max_text_chars: usize,
}

/// An expected failure of a documents operation. Messages name the path and never contain file
/// content.
#[derive(Debug, Eq, PartialEq)]
pub(crate) enum DocumentError {
    Configuration(String),
    Path(String),
    Read(String),
    Format(String),
    Limit(String),
    Cancelled,
    Closed,
}

/// The read-only documents state of one workspace session.
#[derive(Debug)]
pub(crate) struct DocumentsState {
    workspace: Workspace,
    limits: DocumentLimits,
}

/// The bytes of one contained workspace file, read within [`DocumentLimits::max_input_bytes`].
pub(crate) struct DocumentInput {
    pub path: String,
    pub bytes: Vec<u8>,
}

impl DocumentsState {
    pub(crate) fn new(workspace: Workspace, limits: DocumentLimits) -> Self {
        Self { workspace, limits }
    }

    pub(crate) fn limits(&self) -> &DocumentLimits {
        &self.limits
    }

    /// Opens a contained regular file and returns it with its relative path and its size.
    pub(crate) fn open(&self, path: &str) -> Result<(String, File, u64), DocumentError> {
        self.workspace.ensure_open()?;
        let normalized = normalize_relative(path)?;
        let resolved = resolve_contained_file(self.workspace.root(), &normalized)?;
        let file = File::open(&resolved).map_err(|error| {
            DocumentError::Read(format!("cannot open {normalized}: {}", error.kind()))
        })?;
        let size = file
            .metadata()
            .map_err(|error| {
                DocumentError::Read(format!("cannot inspect {normalized}: {}", error.kind()))
            })?
            .len();

        Ok((normalized, file, size))
    }

    /// Reads a complete contained file in chunks and checks `control` before each chunk.
    pub(crate) fn read_input(
        &self,
        path: &str,
        control: &WorkControl,
    ) -> Result<DocumentInput, DocumentError> {
        let (path, file, size) = self.open(path)?;
        let limit = self.limits.max_input_bytes;
        let too_large = || {
            DocumentError::Limit(format!(
                "{path} is larger than the max_input_bytes limit of {limit} bytes"
            ))
        };
        if size > limit {
            return Err(too_large());
        }

        let mut reader = file.take(limit.saturating_add(1));
        let mut bytes = Vec::with_capacity(usize::try_from(size).unwrap_or_default());
        let mut chunk = vec![0_u8; 256 * 1024];
        loop {
            control.checkpoint()?;
            let read = reader.read(&mut chunk).map_err(|error| {
                DocumentError::Read(format!("cannot read {path}: {}", error.kind()))
            })?;
            if read == 0 {
                break;
            }
            bytes.extend_from_slice(&chunk[..read]);
        }
        if bytes.len() as u64 > limit {
            return Err(too_large());
        }

        Ok(DocumentInput { path, bytes })
    }
}

impl From<WorkspaceError> for DocumentError {
    fn from(error: WorkspaceError) -> Self {
        match error {
            WorkspaceError::Path(message) => Self::Path(message),
            WorkspaceError::Closed => Self::Closed,
            WorkspaceError::Cancelled | WorkspaceError::Deadline => Self::Cancelled,
            other => Self::Read(other.to_string()),
        }
    }
}

impl From<WorkStopped> for DocumentError {
    fn from(_: WorkStopped) -> Self {
        Self::Cancelled
    }
}
