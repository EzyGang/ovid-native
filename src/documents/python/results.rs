use pyo3::prelude::*;
use pyo3::types::PyBytes;

use crate::documents::{ByteRange, Extraction, Inspection};

#[pyclass(frozen, skip_from_py_object)]
pub(crate) struct NativeDocumentInspection {
    #[pyo3(get)]
    path: String,
    #[pyo3(get)]
    size: u64,
    #[pyo3(get)]
    sha256: String,
    #[pyo3(get)]
    format: &'static str,
    #[pyo3(get)]
    mime_type: Option<&'static str>,
    #[pyo3(get)]
    encoding: Option<(&'static str, &'static str)>,
    data: Option<Vec<u8>>,
}

#[pyclass(frozen, skip_from_py_object)]
pub(crate) struct NativeDocumentBytes {
    #[pyo3(get)]
    path: String,
    #[pyo3(get)]
    offset: u64,
    #[pyo3(get)]
    total_bytes: u64,
    data: Vec<u8>,
}

#[pyclass(frozen, skip_from_py_object)]
pub(crate) struct NativeDocumentExtraction {
    #[pyo3(get)]
    path: String,
    #[pyo3(get)]
    format: &'static str,
    #[pyo3(get)]
    mime_type: &'static str,
    #[pyo3(get)]
    total_units: usize,
    #[pyo3(get)]
    units: Vec<(usize, Option<String>, String)>,
    #[pyo3(get)]
    size: u64,
    data: Option<Vec<u8>>,
}

#[pymethods]
impl NativeDocumentInspection {
    #[getter]
    fn data<'py>(&self, py: Python<'py>) -> Option<Bound<'py, PyBytes>> {
        self.data.as_deref().map(|data| PyBytes::new(py, data))
    }
}

#[pymethods]
impl NativeDocumentBytes {
    #[getter]
    fn data<'py>(&self, py: Python<'py>) -> Bound<'py, PyBytes> {
        PyBytes::new(py, &self.data)
    }
}

#[pymethods]
impl NativeDocumentExtraction {
    #[getter]
    fn data<'py>(&self, py: Python<'py>) -> Option<Bound<'py, PyBytes>> {
        self.data.as_deref().map(|data| PyBytes::new(py, data))
    }
}

impl From<Inspection> for NativeDocumentInspection {
    fn from(inspection: Inspection) -> Self {
        Self {
            path: inspection.path,
            size: inspection.size,
            sha256: inspection.sha256,
            format: inspection.format.name(),
            mime_type: inspection.mime_type,
            encoding: inspection
                .encoding
                .map(|(name, source)| (name, source.name())),
            data: inspection.data,
        }
    }
}

impl From<ByteRange> for NativeDocumentBytes {
    fn from(range: ByteRange) -> Self {
        Self {
            path: range.path,
            offset: range.offset,
            total_bytes: range.total_bytes,
            data: range.data,
        }
    }
}

impl From<Extraction> for NativeDocumentExtraction {
    fn from(extraction: Extraction) -> Self {
        Self {
            path: extraction.path,
            format: extraction.format.name(),
            mime_type: extraction.mime_type,
            total_units: extraction.total_units,
            units: extraction
                .units
                .into_iter()
                .map(|unit| (unit.number, unit.title, unit.markdown))
                .collect(),
            size: extraction.size,
            data: extraction.data,
        }
    }
}
