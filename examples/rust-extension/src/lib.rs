//! An example workspace extension that writes text files from Rust.
//!
//! Each write holds the shared workspace write lock and records the change, so native operations
//! see a new workspace revision. The Python wrapper publishes the change event.

use std::fs;
use std::path::Path;
use std::sync::{Mutex, PoisonError};

use ovid_native_core::{
    WorkspaceError, normalize_relative, resolve_contained_file, resolve_new_file,
};
use ovid_native_ext::{BorrowedWorkspace, WriteLockGuard};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

/// The workspace write lock, held until `release()`.
#[pyclass(frozen)]
struct HeldWriteLock {
    guard: Mutex<Option<WriteLockGuard>>,
}

#[pymethods]
impl HeldWriteLock {
    fn release(&self) {
        let mut guard = self.guard.lock().unwrap_or_else(PoisonError::into_inner);
        drop(guard.take());
    }
}

/// Writes `text` to the workspace-relative `path` under the workspace write lock.
///
/// Returns the normalized path, `true` for a new file, the file generation and the revision.
#[pyfunction]
fn write_text(
    py: Python<'_>,
    workspace: &Bound<'_, PyAny>,
    path: &str,
    text: String,
) -> PyResult<(String, bool, u64, u64)> {
    let workspace = BorrowedWorkspace::from_py(workspace)?;
    let path = normalize_relative(path).map_err(convert_path_error)?;
    py.detach(move || {
        let _lock = workspace.acquire_write_lock()?;
        let root = Path::new(workspace.get_root()?);
        let (target, created) = match resolve_contained_file(root, &path) {
            Ok(target) => (target, false),
            Err(_) => (
                resolve_new_file(root, &path, false).map_err(convert_path_error)?,
                true,
            ),
        };
        fs::write(target, text)?;
        let change = workspace.mark_file_changed(&path)?;
        Ok((path, created, change.generation, change.revision))
    })
}

/// Acquires the workspace write lock and returns it to Python.
#[pyfunction]
fn hold_write_lock(py: Python<'_>, workspace: &Bound<'_, PyAny>) -> PyResult<HeldWriteLock> {
    let workspace = BorrowedWorkspace::from_py(workspace)?;
    let guard = py.detach(move || workspace.acquire_write_lock())?;
    Ok(HeldWriteLock {
        guard: Mutex::new(Some(guard)),
    })
}

#[pymodule(gil_used = true)]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<HeldWriteLock>()?;
    module.add_function(wrap_pyfunction!(write_text, module)?)?;
    module.add_function(wrap_pyfunction!(hold_write_lock, module)?)?;
    Ok(())
}

fn convert_path_error(error: WorkspaceError) -> PyErr {
    PyValueError::new_err(error.to_string())
}
