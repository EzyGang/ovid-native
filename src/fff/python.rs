use pyo3::prelude::*;

use crate::fff::find::find;
use crate::fff::grep::{check_cancelled, grep};
use crate::fff::multi_grep::grep_multiple;
use crate::fff::python_errors::{add_exceptions, to_python_error};
use crate::fff::python_types::{
    NativeFffConfig, NativeFffFindRequest, NativeFffGrepRequest, NativeFffLimits,
    NativeFffMultiGrepRequest,
};
use crate::fff::types::{
    NativeFffCancellation, NativeFffFindResult, NativeFffGrepResult, NativeFffIndexStatus,
};
use crate::fff::update::update_paths;
use crate::fff::{
    FffError,
    engine::{FffEngineState, NativeFffEngine},
};
use crate::python_boundary::{register_exports, run_request_operation};
use crate::workspace::NativeWorkspace;

#[pyfunction]
fn create_fff_engine(
    workspace: PyRef<'_, NativeWorkspace>,
    config: PyRef<'_, NativeFffConfig>,
    limits: PyRef<'_, NativeFffLimits>,
) -> PyResult<NativeFffEngine> {
    NativeFffEngine::new(
        workspace.inner.clone(),
        config.inner.clone(),
        limits.inner.clone(),
    )
    .map_err(to_python_error)
}

#[pyfunction]
fn start_fff(py: Python<'_>, engine: PyRef<'_, NativeFffEngine>) -> PyResult<NativeFffIndexStatus> {
    let engine = engine.inner.clone();
    py.detach(move || engine.start()).map_err(to_python_error)
}

#[pyfunction]
fn wait_fff_ready(
    py: Python<'_>,
    engine: PyRef<'_, NativeFffEngine>,
    timeout_seconds: f64,
) -> PyResult<NativeFffIndexStatus> {
    let engine = engine.inner.clone();
    py.detach(move || engine.wait_ready(timeout_seconds))
        .map_err(to_python_error)
}

#[pyfunction]
fn get_fff_status(engine: PyRef<'_, NativeFffEngine>) -> PyResult<NativeFffIndexStatus> {
    engine.inner.get_status().map_err(to_python_error)
}

#[pyfunction]
fn rescan_fff_index(
    py: Python<'_>,
    engine: PyRef<'_, NativeFffEngine>,
) -> PyResult<NativeFffIndexStatus> {
    let engine = engine.inner.clone();
    py.detach(move || engine.rescan()).map_err(to_python_error)
}

#[pyfunction]
fn update_fff_paths(
    py: Python<'_>,
    engine: PyRef<'_, NativeFffEngine>,
    changes: Vec<(String, bool)>,
) -> PyResult<bool> {
    let engine = engine.inner.clone();
    py.detach(move || update_paths(&engine, changes))
        .map_err(to_python_error)
}

#[pyfunction]
fn close_fff_engine(py: Python<'_>, engine: PyRef<'_, NativeFffEngine>) -> PyResult<()> {
    let engine = engine.inner.clone();
    py.detach(move || engine.close()).map_err(to_python_error)
}

#[pyfunction]
fn find_fff_paths(
    py: Python<'_>,
    engine: PyRef<'_, NativeFffEngine>,
    request: PyRef<'_, NativeFffFindRequest>,
) -> PyResult<NativeFffFindResult> {
    run_request_operation(
        py,
        &engine.inner,
        &request.inner,
        |engine, request| find(engine, request),
        to_python_error,
    )
}

#[pyfunction]
fn grep_fff(
    py: Python<'_>,
    engine: PyRef<'_, NativeFffEngine>,
    request: PyRef<'_, NativeFffGrepRequest>,
    cancellation: PyRef<'_, NativeFffCancellation>,
) -> PyResult<NativeFffGrepResult> {
    run_grep_operation(py, &engine, &request.inner, &cancellation, grep)
}

#[pyfunction]
fn grep_fff_multiple(
    py: Python<'_>,
    engine: PyRef<'_, NativeFffEngine>,
    request: PyRef<'_, NativeFffMultiGrepRequest>,
    cancellation: PyRef<'_, NativeFffCancellation>,
) -> PyResult<NativeFffGrepResult> {
    run_grep_operation(py, &engine, &request.inner, &cancellation, grep_multiple)
}

#[pyfunction]
fn get_fff_version() -> &'static str {
    "0.10.3"
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module,
        classes [NativeFffEngine, NativeFffCancellation, NativeFffConfig, NativeFffLimits, NativeFffFindRequest, NativeFffGrepRequest, NativeFffMultiGrepRequest],
        functions [create_fff_engine, start_fff, wait_fff_ready, get_fff_status, rescan_fff_index, update_fff_paths, close_fff_engine, find_fff_paths, grep_fff, grep_fff_multiple, get_fff_version]
    );
    add_exceptions(module)
}

fn run_grep_operation<T>(
    py: Python<'_>,
    engine: &NativeFffEngine,
    request: &T,
    cancellation: &NativeFffCancellation,
    operation: fn(
        &FffEngineState,
        T,
        NativeFffCancellation,
    ) -> Result<NativeFffGrepResult, FffError>,
) -> PyResult<NativeFffGrepResult>
where
    T: Clone + Send,
{
    let cancellation = cancellation.clone();
    run_request_operation(
        py,
        &engine.inner,
        request,
        move |engine, request| {
            let signal = cancellation.signal();
            check_cancelled(&signal)?;
            let result = operation(engine, request, cancellation)?;
            check_cancelled(&signal)?;
            Ok(result)
        },
        to_python_error,
    )
}
