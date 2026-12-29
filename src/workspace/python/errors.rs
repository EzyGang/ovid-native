use pyo3::exceptions::PyValueError;

use crate::python_boundary::python_errors;
use crate::workspace::WorkspaceError;
use crate::workspace::python::results::{
    NativeFileChange, convert_native_items, convert_native_lines,
};

python_errors! {
    WorkspaceError;
    NativeWorkspaceReadError: error @ (WorkspaceError::Read(_) | WorkspaceError::Deadline) => error.into_message(),
    NativeWorkspaceEncodingError(NativeWorkspaceReadError): WorkspaceError::Encoding(message) => message,
    NativeWorkspaceBinaryFileError(NativeWorkspaceReadError): WorkspaceError::Binary(message) => message,
    NativeWorkspaceLimitError: WorkspaceError::Limit(message) => message,
    NativeWorkspaceObservationNotFoundError: WorkspaceError::ObservationNotFound(message) => message,
    NativeWorkspaceObservationCollisionError: WorkspaceError::ObservationCollision(message) => message,
    NativeWorkspaceUnseenLineError: WorkspaceError::UnseenLine(message) => message,
    NativeWorkspaceObservedLineChangedError: WorkspaceError::ObservedLineChanged(message) => message,
    NativeWorkspaceStaleError: WorkspaceError::Stale(message) => message,
    NativeWorkspaceEditModeError: WorkspaceError::EditMode(message) => message,
    NativeWorkspacePatchError: WorkspaceError::Patch(message) => message,
    NativeWorkspacePartialCommitError: WorkspaceError::PartialCommit { landed, pending, changes } => (
        "workspace patch committed only part of its operations",
        landed,
        pending,
        convert_native_items::<_, NativeFileChange>(changes),
    ),
    NativeWorkspaceHashlineRejectedError: WorkspaceError::HashlineRejected { message, path, tag, rows } => (
        message,
        path,
        tag,
        convert_native_lines(rows),
    ),
    NativeWorkspaceWriteError: error @ (WorkspaceError::Write(_) | WorkspaceError::Cancelled) => error.into_message(),
    NativeWorkspacePathError: WorkspaceError::Path(message) => message,
    NativeWorkspaceClosedError: error @ WorkspaceError::Closed => error.into_message();
    PyValueError: WorkspaceError::Configuration(message) => message
}
