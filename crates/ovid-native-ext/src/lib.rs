//! Safe access to the workspace of an `ovid_native` session from a third-party PyO3 extension.
//!
//! `ovid_native` gives each rooted session one workspace handle. A Rust extension that gets the
//! handle shares these services with the native operations of the session:
//!
//! - the canonical workspace root
//! - the exclusive write lock across threads and processes
//! - the workspace revision and the file generations
//! - the observation ledger
//!
//! [`BorrowedWorkspace::from_py`] reads the capsule of the `NativeWorkspace` value that
//! `NativeWorkspaceSession.get_extension_workspace_v1()` returns. Each call goes through the C
//! function table in [`abi`], so the extension and `ovid_native` can use different Rust
//! compilers and different crate versions.

pub mod abi;
mod error;
#[cfg(test)]
mod tests;
mod workspace;

pub use error::ExtensionError;
pub use workspace::{BorrowedWorkspace, FileChange, Observation, WriteLockGuard};
