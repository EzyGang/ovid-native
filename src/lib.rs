mod ast;
mod command;
mod discovery;
mod fff;
mod files;
mod line_index;
mod python_boundary;
mod search;
mod workspace;

use pyo3::prelude::*;

const API_VERSION: u16 = 31;

#[pyfunction]
#[must_use]
fn get_runtime_info() -> (&'static str, &'static str, u16) {
    (std::env::consts::OS, std::env::consts::ARCH, API_VERSION)
}

#[pymodule(gil_used = true)]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(get_runtime_info, module)?)?;
    module.add_class::<python_boundary::NativeCancellation>()?;
    command::register(module)?;
    discovery::python::register(module)?;
    workspace::python::register(module)?;
    files::python::register(module)?;
    ast::python::register(module)?;
    fff::python::register(module)?;
    search::python::register(module)
}
