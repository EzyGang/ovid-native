use std::borrow::Cow;

use ovid_native_core::LineRange;
use pyo3::prelude::*;

use crate::python_boundary::register_exports;
use crate::workspace::python::NativeWorkspace;
use crate::workspace::python::results::{
    NativeDirectoryRead, NativeDirectoryTreeRead, NativeFileRead, NativeObservationReceipt,
    NativeObservedSource, convert_native_lines, convert_native_receipt,
};
use crate::workspace::{
    ReadExtent, RehydrationStatus, list_directory, observe_source_lines, read_bytes,
    read_directory_tree, read_file, rehydrate_observation, resolve_observation,
    validate_observed_lines,
};

#[pyfunction]
fn read_workspace_file(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    ranges: Vec<(usize, Option<usize>)>,
    max_rendered: Option<u64>,
) -> PyResult<NativeFileRead> {
    workspace.run(py, move |workspace| {
        let ranges = ranges
            .into_iter()
            .map(|(start, end)| LineRange {
                start,
                end: end.unwrap_or(usize::MAX),
            })
            .collect::<Vec<_>>();
        read_file(&workspace, &path, &ranges, max_rendered)
    })
}

#[pyfunction]
fn read_workspace_bytes(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    max_bytes: u64,
    prefix: bool,
) -> PyResult<(String, Cow<'static, [u8]>, u64)> {
    workspace.run(py, move |workspace| {
        let extent = if prefix {
            ReadExtent::Prefix { max_bytes }
        } else {
            ReadExtent::Complete { max_bytes }
        };
        read_bytes(&workspace, &path, extent)
            .map(|read| (read.path, Cow::Owned(read.bytes), read.size))
    })
}

#[pyfunction]
fn list_workspace_directory(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    depth: usize,
) -> PyResult<NativeDirectoryRead> {
    workspace.run(py, move |workspace| {
        list_directory(&workspace, &path, depth)
    })
}

#[pyfunction]
fn read_workspace_directory_tree(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    depth: usize,
    child_limit: usize,
) -> PyResult<NativeDirectoryTreeRead> {
    workspace.run(py, move |workspace| {
        read_directory_tree(&workspace, &path, depth, child_limit)
    })
}

#[pyfunction]
fn resolve_workspace_observation(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    tag: String,
) -> PyResult<NativeObservationReceipt> {
    workspace.run(py, move |workspace| {
        resolve_observation(&workspace, &path, &tag).map(convert_native_receipt)
    })
}

#[pyfunction]
fn validate_workspace_observed_lines(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    tag: String,
    lines: Vec<usize>,
) -> PyResult<NativeObservationReceipt> {
    workspace.run(py, move |workspace| {
        validate_observed_lines(&workspace, &path, &tag, &lines).map(convert_native_receipt)
    })
}

#[pyfunction]
fn observe_workspace_source_lines(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    claims: Vec<(usize, String)>,
    spans: Vec<(usize, usize, usize, usize)>,
    complete_presentation: bool,
) -> PyResult<NativeObservedSource> {
    workspace.run(py, move |workspace| {
        observe_source_lines(&workspace, &path, &claims, &spans, complete_presentation).map(
            |(receipt, lines)| -> NativeObservedSource {
                (convert_native_receipt(receipt), convert_native_lines(lines))
            },
        )
    })
}

#[pyfunction]
fn rehydrate_workspace_observation(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    content_sha256: String,
    line_numbers: Vec<usize>,
    complete_presentation: bool,
) -> PyResult<&'static str> {
    workspace.run(py, move |workspace| {
        rehydrate_observation(
            &workspace,
            &path,
            &content_sha256,
            &line_numbers,
            complete_presentation,
        )
        .map(|status| match status {
            RehydrationStatus::Restored => "restored",
            RehydrationStatus::Stale => "stale",
            RehydrationStatus::Skipped => "skipped",
        })
    })
}

pub(super) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [], functions [
        read_workspace_file, read_workspace_bytes, list_workspace_directory, read_workspace_directory_tree,
        resolve_workspace_observation, validate_workspace_observed_lines, observe_workspace_source_lines,
        rehydrate_workspace_observation,
    ]);
    Ok(())
}
