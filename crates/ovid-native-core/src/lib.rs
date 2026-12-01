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
mod observation_types;
mod observations;
mod path;
mod policy;
mod scan;
#[cfg(test)]
mod scan_deadline_tests;
mod scan_entry;
mod scan_found;
mod scan_parallel;
#[cfg(test)]
mod scan_tests;
mod selection;
#[cfg(test)]
mod tests;
mod text;
mod types;
mod workspace;
#[cfg(test)]
mod workspace_tests;

pub use control::{Cancellation, WorkControl, WorkStopped};
pub use digest::sha256;
pub use error::WorkspaceError;
pub use observation_types::{Authorization, LineRange, ObservationReceipt, RenderedLine};
pub use observations::ObservationLedger;
pub use ovid_native_process::ProcessScope;
pub use path::{
    normalize_relative, normalize_relative_directory, relative_path, resolve_contained_directory,
    resolve_contained_file, resolve_new_file,
};
pub use policy::{PolicyGeneration, WorkspacePolicy};
pub use text::{LineEnding, NormalizedText, TextSerialization};
pub use types::{
    MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, ScanResult, ScanSummary, WorkCompletion,
    WorkspaceEntry, WorkspaceFileType,
};
pub use workspace::{Workspace, WorkspaceWriteGuard};
