// The capsule exposes the workspace through a versioned C ABI. It is the reviewed unsafe module.
#[allow(unsafe_code)]
mod capsule;
pub(crate) mod errors;
mod lifecycle;
mod reads;
mod results;

use ovid_native_core::Workspace;
use pyo3::prelude::*;

use crate::python_boundary::register_exports;
use crate::workspace::WorkspaceError;
use crate::workspace::python::errors::to_python_error;

#[pyclass(frozen)]
#[derive(Clone, Debug)]
pub(crate) struct NativeWorkspace {
    pub(crate) inner: Workspace,
}

impl NativeWorkspace {
    fn run<T, F>(&self, py: Python<'_>, operation: F) -> PyResult<T>
    where
        F: FnOnce(&Workspace) -> Result<T, WorkspaceError> + Send,
        T: Send,
    {
        py.detach(|| operation(&self.inner))
            .map_err(to_python_error)
    }
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [NativeWorkspace], functions []);
    errors::add_exceptions(module)?;
    lifecycle::register(module)?;
    reads::register(module)
}
