// The capsule exposes the workspace through a versioned C ABI. It is the reviewed unsafe module.
#[allow(unsafe_code)]
mod capsule;
pub(crate) mod errors;
mod lifecycle;
mod reads;
pub(crate) mod results;

use ovid_native_core::{Cancellation, Workspace};
use pyo3::prelude::*;

use crate::python_boundary::register_exports;
use crate::workspace::WorkspaceError;
use crate::workspace::python::errors::to_python_error;

#[pyclass(frozen, skip_from_py_object)]
#[derive(Clone, Debug)]
pub(crate) struct NativeWorkspace {
    pub(crate) inner: Workspace,
}

impl NativeWorkspace {
    fn new(workspace: Workspace) -> Self {
        Self { inner: workspace }
    }
}

#[pyclass(frozen, skip_from_py_object)]
#[derive(Clone, Debug)]
pub(crate) struct NativeWorkspaceCancellation {
    inner: Cancellation,
}

#[pymethods]
impl NativeWorkspaceCancellation {
    #[new]
    fn new() -> Self {
        Self {
            inner: Cancellation::new(),
        }
    }

    fn cancel(&self) {
        self.inner.cancel();
    }
}

impl NativeWorkspaceCancellation {
    pub(crate) fn token(&self) -> Cancellation {
        self.inner.clone()
    }
}

impl NativeWorkspace {
    fn run<T, U, F>(&self, py: Python<'_>, operation: F) -> PyResult<U>
    where
        F: FnOnce(Workspace) -> Result<T, WorkspaceError> + Send,
        U: From<T> + Send,
    {
        let workspace = self.inner.clone();
        py.detach(move || operation(workspace).map(U::from).map_err(to_python_error))
    }
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [NativeWorkspace, NativeWorkspaceCancellation], functions []);
    errors::register(module)?;
    lifecycle::register(module)?;
    reads::register(module)
}
