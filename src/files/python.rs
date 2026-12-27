mod lifecycle;
mod mutations;

use std::sync::Arc;

use pyo3::prelude::*;

use crate::files::{FilesState, MutationContext};
use crate::python_boundary::register_exports;
use crate::workspace::python::NativeWorkspaceCancellation;
use crate::workspace::python::errors::to_python_error;
use crate::workspace::python::results::NativeEditResult;
use crate::workspace::{EditResult, WorkspaceError, list_patch_paths};

#[pyclass(frozen)]
#[derive(Clone, Debug)]
pub(crate) struct NativeFilesState {
    inner: Arc<FilesState>,
}

#[pyclass(frozen)]
#[derive(Clone, Debug)]
struct NativeWorkspaceMutation {
    context: MutationContext,
}

#[pymethods]
impl NativeWorkspaceMutation {
    #[getter]
    fn mode(&self) -> &str {
        &self.context.mode
    }

    #[getter]
    fn mode_generation(&self) -> u64 {
        self.context.mode_generation
    }

    #[getter]
    fn policy_generation(&self) -> u64 {
        self.context.policy_generation
    }

    #[getter]
    fn edit_policy_generation(&self) -> u64 {
        self.context.edit_policy_generation
    }
}

impl NativeFilesState {
    fn write<F>(
        &self,
        py: Python<'_>,
        cancellation: &NativeWorkspaceCancellation,
        operation: F,
    ) -> PyResult<NativeEditResult>
    where
        F: FnOnce(&FilesState, MutationContext) -> Result<EditResult, WorkspaceError> + Send,
    {
        let cancellation = cancellation.token();
        self.run(py, move |files| {
            let context = MutationContext::write(
                files.workspace().get_policy()?,
                files.get_edit_policy()?,
                cancellation,
            );
            operation(files, context)
        })
    }

    fn mutate<F>(
        &self,
        py: Python<'_>,
        mutation: &NativeWorkspaceMutation,
        cancellation: &NativeWorkspaceCancellation,
        operation: F,
    ) -> PyResult<NativeEditResult>
    where
        F: FnOnce(&FilesState, MutationContext) -> Result<EditResult, WorkspaceError> + Send,
    {
        let mut context = mutation.context.clone();
        context.cancellation = cancellation.token();
        self.run(py, move |files| operation(files, context))
    }

    fn run<F>(&self, py: Python<'_>, operation: F) -> PyResult<NativeEditResult>
    where
        F: FnOnce(&FilesState) -> Result<EditResult, WorkspaceError> + Send,
    {
        let files = Arc::clone(&self.inner);
        py.detach(move || {
            operation(&files)
                .map(NativeEditResult::from)
                .map_err(to_python_error)
        })
    }
}

#[pyfunction]
fn list_workspace_patch_paths(py: Python<'_>, input: String) -> PyResult<Vec<String>> {
    py.detach(move || list_patch_paths(&input))
        .map_err(to_python_error)
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(
        module,
        classes [NativeFilesState, NativeWorkspaceMutation],
        functions [list_workspace_patch_paths]
    );
    lifecycle::register(module)?;
    mutations::register(module)
}
