mod lifecycle;
mod mutations;

use pyo3::prelude::*;

use crate::files::{FilesState, MutationContext};
use crate::python_boundary::register_exports;

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [FilesState, MutationContext], functions []);
    lifecycle::register(module)?;
    mutations::register(module)
}
