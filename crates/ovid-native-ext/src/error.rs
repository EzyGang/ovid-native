use std::error::Error;
use std::fmt;

use pyo3::PyErr;
use pyo3::exceptions::{PyRuntimeError, PyTypeError};

use crate::abi::{ABI_VERSION, CAPSULE_NAME, OvidStatus};

/// A failure of [`crate::BorrowedWorkspace`].
#[derive(Debug)]
pub enum ExtensionError {
    /// The call of `__ovid_capsule__()` raised a Python exception.
    Python(PyErr),
    /// The object did not return a valid capsule named [`CAPSULE_NAME`].
    CapsuleName,
    /// The table has an ABI version other than [`ABI_VERSION`].
    AbiVersion {
        /// The ABI version of the table.
        found: u32,
    },
    /// The table is smaller than [`crate::abi::OvidWorkspaceApiV1`].
    StructSize {
        /// The size of the table in bytes.
        found: u32,
        /// The smallest size in bytes that this crate accepts.
        required: usize,
    },
    /// A capsule entry returned a failure status.
    Status {
        /// The name of the table field of the entry.
        entry: &'static str,
        /// The status of the entry.
        status: OvidStatus,
    },
    /// A capsule entry returned [`OvidStatus::OK`] with an output that breaks the ABI contract.
    InvalidOutput {
        /// The name of the table field of the entry.
        entry: &'static str,
    },
}

impl fmt::Display for ExtensionError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Python(error) => write!(formatter, "cannot get the workspace capsule: {error}"),
            Self::CapsuleName => write!(
                formatter,
                "object did not return a capsule named {}",
                CAPSULE_NAME.to_string_lossy()
            ),
            Self::AbiVersion { found } => write!(
                formatter,
                "workspace capsule has ABI version {found}, expected {ABI_VERSION}"
            ),
            Self::StructSize { found, required } => write!(
                formatter,
                "workspace capsule table has {found} bytes, expected at least {required}"
            ),
            Self::Status { entry, status } => {
                write!(formatter, "workspace {entry} failed: {status}")
            }
            Self::InvalidOutput { entry } => {
                write!(formatter, "workspace {entry} returned an invalid output")
            }
        }
    }
}

impl Error for ExtensionError {
    fn source(&self) -> Option<&(dyn Error + 'static)> {
        match self {
            Self::Python(error) => Some(error),
            _ => None,
        }
    }
}

impl From<PyErr> for ExtensionError {
    fn from(error: PyErr) -> Self {
        Self::Python(error)
    }
}

/// Converts the error to `TypeError` for an incompatible capsule and to `RuntimeError` for a
/// failed entry. A Python exception stays unchanged.
impl From<ExtensionError> for PyErr {
    fn from(error: ExtensionError) -> Self {
        match error {
            ExtensionError::Python(error) => error,
            ExtensionError::CapsuleName
            | ExtensionError::AbiVersion { .. }
            | ExtensionError::StructSize { .. } => PyTypeError::new_err(error.to_string()),
            ExtensionError::Status { .. } | ExtensionError::InvalidOutput { .. } => {
                PyRuntimeError::new_err(error.to_string())
            }
        }
    }
}
