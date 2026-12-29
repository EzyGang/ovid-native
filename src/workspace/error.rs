use ovid_native_core::{RenderedLine, WorkStopped};

use crate::workspace::FileChange;

#[derive(Debug)]
pub(crate) enum WorkspaceError {
    Configuration(String),
    Path(String),
    Read(String),
    Encoding(String),
    Binary(String),
    Limit(String),
    ObservationNotFound(String),
    ObservationCollision(String),
    UnseenLine(String),
    ObservedLineChanged(String),
    Stale(String),
    EditMode(String),
    Patch(String),
    HashlineRejected {
        message: String,
        path: String,
        tag: String,
        rows: Vec<RenderedLine>,
    },
    PartialCommit {
        landed: Vec<String>,
        pending: Vec<String>,
        changes: Vec<FileChange>,
    },
    Write(String),
    Cancelled,
    Closed,
    Deadline,
}

impl WorkspaceError {
    #[must_use]
    pub(crate) fn into_message(self) -> String {
        match self {
            Self::Configuration(message)
            | Self::Path(message)
            | Self::Read(message)
            | Self::Encoding(message)
            | Self::Binary(message)
            | Self::Limit(message)
            | Self::ObservationNotFound(message)
            | Self::ObservationCollision(message)
            | Self::UnseenLine(message)
            | Self::ObservedLineChanged(message)
            | Self::Stale(message)
            | Self::EditMode(message)
            | Self::Patch(message)
            | Self::Write(message) => message,
            Self::HashlineRejected { message, .. } => message,
            Self::PartialCommit {
                landed, pending, ..
            } => format!(
                "workspace operation committed [{}] with pending [{}]",
                landed.join(", "),
                pending.join(", ")
            ),
            Self::Cancelled => "workspace operation was cancelled".to_owned(),
            Self::Closed => "workspace is closed".to_owned(),
            Self::Deadline => "workspace operation reached its deadline".to_owned(),
        }
    }
}

impl From<ovid_native_core::WorkspaceError> for WorkspaceError {
    fn from(error: ovid_native_core::WorkspaceError) -> Self {
        use ovid_native_core::WorkspaceError as E;

        match error {
            E::Configuration(message) => Self::Configuration(message),
            E::Path(message) => Self::Path(message),
            E::Read(message) => Self::Read(message),
            E::Encoding(message) => Self::Encoding(message),
            E::Binary(message) => Self::Binary(message),
            E::ObservationNotFound(message) => Self::ObservationNotFound(message),
            E::ObservationCollision(message) => Self::ObservationCollision(message),
            E::UnseenLine(message) => Self::UnseenLine(message),
            E::ObservedLineChanged(message) => Self::ObservedLineChanged(message),
            E::Stale(message) => Self::Stale(message),
            E::Write(message) => Self::Write(message),
            E::Cancelled => Self::Cancelled,
            E::Closed => Self::Closed,
            E::Deadline => Self::Deadline,
        }
    }
}

impl From<WorkStopped> for WorkspaceError {
    fn from(stopped: WorkStopped) -> Self {
        ovid_native_core::WorkspaceError::from(stopped).into()
    }
}
