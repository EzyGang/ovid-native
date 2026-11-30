use pyo3::prelude::*;

use crate::files::python::{NativeFilesState, NativeWorkspaceMutation};
use crate::python_boundary::register_exports;
use crate::workspace::hashline_types::{HashlineOperation, HashlineSection};
use crate::workspace::python::NativeWorkspaceCancellation;
use crate::workspace::python::results::NativeEditResult;
use crate::workspace::{
    apply_patch_operations, create_text_file, delete_text_file, move_text_file, parse_apply_patch,
    parse_structured_patch, replace_text, replace_text_file,
};

type NativeHashlineOperation = (
    String,
    Option<usize>,
    Option<String>,
    Option<usize>,
    Option<String>,
    Vec<String>,
    Option<String>,
    Option<String>,
);
type NativeHashlineSection = (String, String, Vec<NativeHashlineOperation>);

#[pyfunction]
fn files_create_file(
    py: Python<'_>,
    files: PyRef<'_, NativeFilesState>,
    path: String,
    content: String,
    create_parents: bool,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeEditResult> {
    files.write(py, &cancellation, move |files, context| {
        create_text_file(files.workspace(), &path, &content, create_parents, &context)
    })
}

#[pyfunction]
fn files_replace_file(
    py: Python<'_>,
    files: PyRef<'_, NativeFilesState>,
    path: String,
    content: String,
    expected_observation: String,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeEditResult> {
    files.write(py, &cancellation, move |files, context| {
        replace_text_file(
            files.workspace(),
            &path,
            &content,
            &expected_observation,
            &context,
        )
    })
}

#[pyfunction]
fn files_delete_file(
    py: Python<'_>,
    files: PyRef<'_, NativeFilesState>,
    path: String,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeEditResult> {
    files.write(py, &cancellation, move |files, context| {
        delete_text_file(files.workspace(), &path, &context)
    })
}

#[pyfunction]
fn files_move_file(
    py: Python<'_>,
    files: PyRef<'_, NativeFilesState>,
    path: String,
    destination: String,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeEditResult> {
    files.write(py, &cancellation, move |files, context| {
        move_text_file(files.workspace(), &path, &destination, &context)
    })
}

#[pyfunction]
fn files_replace_text(
    py: Python<'_>,
    files: PyRef<'_, NativeFilesState>,
    mutation: PyRef<'_, NativeWorkspaceMutation>,
    path: String,
    replacement: (String, String, bool),
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeEditResult> {
    files.mutate(py, &mutation, &cancellation, move |files, context| {
        replace_text(
            files.workspace(),
            &path,
            &replacement.0,
            &replacement.1,
            replacement.2,
            &context,
        )
    })
}

#[pyfunction]
fn files_patch(
    py: Python<'_>,
    files: PyRef<'_, NativeFilesState>,
    mutation: PyRef<'_, NativeWorkspaceMutation>,
    path: String,
    edits: Vec<(String, Option<String>, Option<String>)>,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeEditResult> {
    files.mutate(py, &mutation, &cancellation, move |files, context| {
        let operations = parse_structured_patch(&path, &edits)?;
        apply_patch_operations(files.workspace(), &operations, &context, "patch")
    })
}

#[pyfunction]
fn files_apply_patch(
    py: Python<'_>,
    files: PyRef<'_, NativeFilesState>,
    mutation: PyRef<'_, NativeWorkspaceMutation>,
    input: String,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeEditResult> {
    files.mutate(py, &mutation, &cancellation, move |files, context| {
        let operations = parse_apply_patch(&input)?;
        apply_patch_operations(files.workspace(), &operations, &context, "apply_patch")
    })
}

#[pyfunction]
fn files_hashline(
    py: Python<'_>,
    files: PyRef<'_, NativeFilesState>,
    mutation: PyRef<'_, NativeWorkspaceMutation>,
    sections: Vec<NativeHashlineSection>,
    cancellation: PyRef<'_, NativeWorkspaceCancellation>,
) -> PyResult<NativeEditResult> {
    let sections = sections
        .into_iter()
        .map(|(path, tag, operations)| HashlineSection {
            path,
            tag,
            operations: operations
                .into_iter()
                .map(
                    |(kind, start, start_hash, end, end_hash, body, register, destination)| {
                        HashlineOperation {
                            kind,
                            start,
                            start_hash,
                            end,
                            end_hash,
                            body,
                            register,
                            destination,
                        }
                    },
                )
                .collect(),
        })
        .collect::<Vec<_>>();
    files.mutate(py, &mutation, &cancellation, move |files, context| {
        files.apply_hashline(&sections, &context)
    })
}

pub(super) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module, classes [], functions [
        files_create_file, files_replace_file, files_delete_file, files_move_file,
        files_replace_text, files_patch, files_apply_patch, files_hashline,
    ]);
    Ok(())
}
