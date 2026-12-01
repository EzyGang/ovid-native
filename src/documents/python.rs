mod results;

use std::sync::Arc;

use ovid_native_core::WorkControl;
use pyo3::prelude::*;

use crate::documents::python::results::{
    NativeDocumentBytes, NativeDocumentExtraction, NativeDocumentInspection,
};
use crate::documents::{
    DecodedText, DocumentError, DocumentLimits, DocumentsState, Table, decode_text, extract,
    inspect, read_bytes, read_table,
};
use crate::python_boundary::{python_errors, register_exports};
use crate::workspace::NativeWorkspace;
use crate::workspace::python::NativeWorkspaceCancellation;

python_errors! {
    DocumentError;
    NativeDocumentsConfigurationError: DocumentError::Configuration(message) => message,
    NativeDocumentsPathError: DocumentError::Path(message) => message,
    NativeDocumentsReadError: DocumentError::Read(message) => message,
    NativeDocumentsFormatError: DocumentError::Format(message) => message,
    NativeDocumentsLimitError: DocumentError::Limit(message) => message,
    NativeDocumentsCancelledError: DocumentError::Cancelled => "documents operation was cancelled",
    NativeDocumentsClosedError: DocumentError::Closed => "workspace is closed",
}

#[pyclass(frozen, skip_from_py_object)]
struct NativeDocumentsState {
    inner: Arc<DocumentsState>,
}

type NativeDocumentLimits = (u64, usize, usize, usize, u64, usize);

#[pyfunction]
fn documents_create(
    workspace: PyRef<'_, NativeWorkspace>,
    limits: NativeDocumentLimits,
) -> NativeDocumentsState {
    let (max_input_bytes, max_pages, max_rows, max_columns, max_decompressed_bytes, max_text_chars) =
        limits;
    NativeDocumentsState {
        inner: Arc::new(DocumentsState::new(
            workspace.inner.clone(),
            DocumentLimits {
                max_input_bytes,
                max_pages,
                max_rows,
                max_columns,
                max_decompressed_bytes,
                max_text_chars,
            },
        )),
    }
}

#[pyfunction]
fn documents_inspect(
    py: Python<'_>,
    documents: PyRef<'_, NativeDocumentsState>,
    path: String,
    max_data_bytes: u64,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeDocumentInspection> {
    run(py, &documents, &cancellation, move |state, control| {
        inspect(state, &path, max_data_bytes, control)
    })
}

#[pyfunction]
fn documents_read_bytes(
    py: Python<'_>,
    documents: PyRef<'_, NativeDocumentsState>,
    path: String,
    window: (u64, u64),
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeDocumentBytes> {
    run(py, &documents, &cancellation, move |state, control| {
        read_bytes(state, &path, window.0, window.1, control)
    })
}

#[pyfunction]
#[pyo3(signature = (documents, path, encoding, cancellation))]
fn documents_decode_text(
    py: Python<'_>,
    documents: PyRef<'_, NativeDocumentsState>,
    path: String,
    encoding: Option<String>,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<DecodedText> {
    run(py, &documents, &cancellation, move |state, control| {
        decode_text(state, &path, encoding.as_deref(), control)
    })
}

#[pyfunction]
fn documents_extract(
    py: Python<'_>,
    documents: PyRef<'_, NativeDocumentsState>,
    path: String,
    window: (usize, usize),
    max_data_bytes: u64,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeDocumentExtraction> {
    run(py, &documents, &cancellation, move |state, control| {
        extract(state, &path, window.0, window.1, max_data_bytes, control)
    })
}

#[pyfunction]
#[pyo3(signature = (documents, path, sheet, window, cancellation))]
fn documents_read_table(
    py: Python<'_>,
    documents: PyRef<'_, NativeDocumentsState>,
    path: String,
    sheet: Option<String>,
    window: (usize, usize),
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<Table> {
    run(py, &documents, &cancellation, move |state, control| {
        read_table(state, &path, sheet.as_deref(), window.0, window.1, control)
    })
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [
        NativeDocumentsState, NativeDocumentInspection, NativeDocumentBytes, DecodedText,
        NativeDocumentExtraction, Table,
    ], functions [
        documents_create, documents_inspect, documents_read_bytes, documents_decode_text,
        documents_extract, documents_read_table,
    ]);
    add_exceptions(module)
}

fn run<T, U, F>(
    py: Python<'_>,
    documents: &NativeDocumentsState,
    cancellation: &NativeWorkspaceCancellation,
    operation: F,
) -> PyResult<U>
where
    F: FnOnce(&DocumentsState, &WorkControl) -> Result<T, DocumentError> + Send,
    T: Send,
    U: From<T>,
{
    let state = Arc::clone(&documents.inner);
    let control = WorkControl::new(cancellation.token(), None);
    py.detach(move || operation(&state, &control))
        .map(U::from)
        .map_err(to_python_error)
}
