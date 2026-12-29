use std::path::Path;
use std::time::Duration;

use ovid_native_core::{Cancellation, WorkControl};
use pyo3::prelude::*;

use crate::discovery::{
    DiscoveryError, NamedFileRequest, discover_named_files, find_ancestor_entry, read_text_files,
};
use crate::python_boundary::{format_completion, python_errors, register_exports};

python_errors! {
    DiscoveryError;
    NativeDiscoveryConfigurationError: DiscoveryError::Configuration(message) => message,
    NativeDiscoveryPathError: DiscoveryError::Path(message) => message,
    NativeDiscoveryReadError: DiscoveryError::Read(message) => message,
    NativeDiscoveryCancelledError: DiscoveryError::Cancelled => "file discovery was cancelled",
}

type NativeTextFileBatch = (Vec<(String, String)>, Vec<(String, String)>);

#[pyclass(frozen)]
struct NativeDiscoveryCancellation {
    inner: Cancellation,
}

#[pymethods]
impl NativeDiscoveryCancellation {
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

#[pyfunction]
fn find_discovery_ancestor_entry(
    py: Python<'_>,
    start: String,
    name: String,
) -> PyResult<Option<String>> {
    py.detach(|| find_ancestor_entry(Path::new(&start), &name))
        .map(|path| path.map(|value| value.to_string_lossy().into_owned()))
        .map_err(to_python_error)
}

#[pyfunction]
fn read_discovery_text_files(
    py: Python<'_>,
    paths: Vec<String>,
    max_bytes: u64,
    cancellation: PyRef<'_, NativeDiscoveryCancellation>,
) -> PyResult<NativeTextFileBatch> {
    let control = WorkControl::new(cancellation.inner.clone(), None);
    py.detach(|| read_text_files(paths, max_bytes, &control))
        .map(|batch| (batch.files, batch.skipped))
        .map_err(to_python_error)
}

#[pyfunction]
fn find_discovery_named_files(
    py: Python<'_>,
    root: String,
    filename: String,
    exclude_directories: Vec<String>,
    limits: (usize, usize, f64),
    cancellation: PyRef<'_, NativeDiscoveryCancellation>,
) -> PyResult<(Vec<String>, &'static str)> {
    let (max_depth, limit, timeout_seconds) = limits;
    if !timeout_seconds.is_finite() || timeout_seconds <= 0.0 || timeout_seconds > 30.0 {
        return Err(NativeDiscoveryConfigurationError::new_err(
            "named file discovery timeout must be greater than zero and at most 30 seconds",
        ));
    }
    let request = NamedFileRequest {
        filename,
        max_depth,
        limit,
        exclude_directories,
    };
    let control = WorkControl::new(
        cancellation.inner.clone(),
        Some(Duration::from_secs_f64(timeout_seconds)),
    );

    py.detach(|| discover_named_files(Path::new(&root), &request, &control))
        .map(|result| (result.paths, format_completion(result.completion)))
        .map_err(to_python_error)
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [NativeDiscoveryCancellation], functions [
        find_discovery_ancestor_entry, read_discovery_text_files, find_discovery_named_files,
    ]);
    add_exceptions(module)
}
