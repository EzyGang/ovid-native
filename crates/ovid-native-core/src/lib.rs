//! Workspace primitives for Ovid native extensions.
//!
//! A [`Workspace`] owns one canonical root directory. It gives these services:
//!
//! - containment of workspace-relative paths
//! - a workspace revision and a generation for each file
//! - one exclusive write guard across threads and processes
//! - the observation ledger, which records the lines that a reader saw
//! - bounded scans with cooperative cancellation and deadlines
//!
//! [`ProcessScope`] contains the processes that one command starts.
#![deny(missing_docs)]

mod control;
mod digest;
mod error;
mod line_ending;
mod observation_types;
mod observations;
mod path;
mod path_identity;
mod policy;
mod scan;
mod scan_entry;
mod scan_found;
mod scan_parallel;
mod selection;
#[cfg(test)]
mod tests;
mod text;
mod types;
mod workspace;

pub use control::{Cancellation, WorkControl, WorkStopped};
pub use digest::compute_sha256;
pub use error::WorkspaceError;
pub use line_ending::LineEnding;
pub use observation_types::{Authorization, EditSpan, LineRange, ObservationReceipt, RenderedLine};
pub use observations::ObservationLedger;
pub use ovid_native_process::ProcessScope;
pub use path::{
    format_relative_path, resolve_contained_directory, resolve_contained_file, resolve_new_file,
};
pub use path_identity::{normalize_relative, normalize_relative_directory};
pub use policy::{PolicyGeneration, WorkspacePolicy};
pub use text::{NormalizedText, TextSerialization, normalize_line_endings};
pub use types::{
    MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, ScanResult, ScanSummary, WorkCompletion,
    WorkspaceEntry, WorkspaceFileType,
};
pub use workspace::{Workspace, WorkspaceWriteGuard};
