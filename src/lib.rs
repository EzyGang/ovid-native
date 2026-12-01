mod ast;
mod command;
mod discovery;
mod documents;
mod fff;
mod files;
mod python_boundary;
mod search;
mod workspace;

use pyo3::prelude::*;

const API_VERSION: u16 = 23;

#[pyfunction]
#[must_use]
fn runtime_info() -> (&'static str, &'static str, u16) {
    (std::env::consts::OS, std::env::consts::ARCH, API_VERSION)
}

#[pymodule(gil_used = true)]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(runtime_info, module)?)?;
    command::register(module)?;
    discovery::register_module(module)?;
    workspace::python::register(module)?;
    files::python::register(module)?;
    documents::python::register(module)?;
    ast::register_module(module)?;
    fff::register_module(module)?;
    search::register_module(module)?;
    Ok(())
}
