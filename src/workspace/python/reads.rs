use std::borrow::Cow;

use ovid_native_core::LineRange;
use pyo3::prelude::*;

use crate::python_boundary::register_exports;
use crate::workspace::python::NativeWorkspace;
use crate::workspace::python::results::{
    NativeDirectoryRead, NativeDirectoryTreeRead, NativeFileRead, NativeObservationReceipt,
    NativeObservedSource, native_lines, native_receipt,
};
use crate::workspace::{
    ReadExtent, RehydrationStatus, list_directory, observe_source_lines, read_bytes,
    read_directory_tree, read_file, rehydrate_observation, resolve_observation,
    validate_observed_lines,
};

#[pyfunction]
fn workspace_read_file(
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
fn workspace_read_bytes(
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
fn workspace_list_directory(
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
fn workspace_read_directory_tree(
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
fn workspace_resolve_observation(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    tag: String,
) -> PyResult<NativeObservationReceipt> {
    workspace.run(py, move |workspace| {
        resolve_observation(&workspace, &path, &tag).map(native_receipt)
    })
}

#[pyfunction]
fn workspace_validate_observed_lines(
    py: Python<'_>,
    workspace: PyRef<'_, NativeWorkspace>,
    path: String,
    tag: String,
    lines: Vec<usize>,
) -> PyResult<NativeObservationReceipt> {
    workspace.run(py, move |workspace| {
        validate_observed_lines(&workspace, &path, &tag, &lines).map(native_receipt)
    })
}

#[pyfunction]
fn workspace_observe_source_lines(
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
                (native_receipt(receipt), native_lines(lines))
            },
        )
    })
}

#[pyfunction]
fn workspace_rehydrate_observation(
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
        workspace_read_file, workspace_read_bytes, workspace_list_directory, workspace_read_directory_tree,
        workspace_resolve_observation, workspace_validate_observed_lines, workspace_observe_source_lines,
        workspace_rehydrate_observation,
    ]);
    Ok(())
}
