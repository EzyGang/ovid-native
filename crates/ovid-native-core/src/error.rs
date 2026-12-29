use std::error::Error;
use std::fmt;

use crate::WorkStopped;

/// An expected failure of a workspace operation.
///
/// Each variant with a message carries a description for the user. The message never contains
/// file content.
#[derive(Debug)]
pub enum WorkspaceError {
    /// The workspace root, a request or the workspace state is not valid.
    Configuration(String),
    /// A workspace-relative path is not valid or resolves outside the workspace.
    Path(String),
    /// A file cannot be opened, inspected or read.
    Read(String),
    /// A file is not valid UTF-8.
    Encoding(String),
    /// A file contains a NUL byte.
    Binary(String),
    /// The observation ledger does not hold the requested observation.
    ObservationNotFound(String),
    /// An observation tag identifies more than one file content.
    ObservationCollision(String),
    /// A required line was not observed.
    UnseenLine(String),
    /// An observed line changed or no longer exists.
    ObservedLineChanged(String),
    /// An observation or a file is older than the current file content.
    Stale(String),
    /// A write or the workspace lock failed.
    Write(String),
    /// The operation stopped because its cancellation flag is cancelled.
    Cancelled,
    /// The workspace is closed.
    Closed,
    /// The operation reached its deadline.
    Deadline,
}

impl fmt::Display for WorkspaceError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Configuration(message)
            | Self::Path(message)
            | Self::Read(message)
            | Self::Encoding(message)
            | Self::Binary(message)
            | Self::ObservationNotFound(message)
            | Self::ObservationCollision(message)
            | Self::UnseenLine(message)
            | Self::ObservedLineChanged(message)
            | Self::Stale(message)
            | Self::Write(message) => formatter.write_str(message),
            Self::Cancelled => formatter.write_str("workspace operation was cancelled"),
            Self::Closed => formatter.write_str("workspace is closed"),
            Self::Deadline => formatter.write_str("workspace operation reached its deadline"),
        }
    }
}

impl Error for WorkspaceError {}

impl From<WorkStopped> for WorkspaceError {
    fn from(stopped: WorkStopped) -> Self {
        match stopped {
            WorkStopped::Cancelled => Self::Cancelled,
            WorkStopped::Deadline => Self::Deadline,
        }
    }
}
