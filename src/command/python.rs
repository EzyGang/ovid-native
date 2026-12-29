use std::path::PathBuf;
use std::time::Duration;

use pyo3::prelude::*;

use crate::command::jobs::{CommandJobRequest, NativeCommandJobs};
use crate::command::output::OutputArtifact;
use crate::command::parse::python::parse_command_text;
use crate::command::records::{ReapReport, ReapedProcess, reap_orphans};
use crate::command::{CommandCancellation, CommandError, CommandRequest, CommandResult, execute};
use crate::python_boundary::{native_tuples, python_errors, register_exports};
use crate::workspace::NativeWorkspace;

native_tuples! {
    ReapReport { stopped, skipped_live_owners }
    ReapedProcess { pid, owner_tag, command_hash_prefix }
}

python_errors! {
    CommandError;
    NativeCommandConfigurationError: error @ CommandError::Configuration(_) => error.to_string(),
    NativeCommandPathError: error @ CommandError::Path(_) => error.to_string(),
    NativeCommandExecutionError: error @ (CommandError::Execution(_) | CommandError::Output(_)) => error.to_string(),
    NativeCommandCancelledError: error @ CommandError::Cancelled => error.to_string(),
    NativeCommandClosedError: error @ CommandError::Closed => error.to_string(),
    NativeCommandJobLimitError: error @ CommandError::JobLimit(_) => error.to_string(),
    NativeCommandJobNotFoundError: error @ CommandError::JobNotFound(_) => error.to_string(),
    NativeCommandSyntaxError: error @ CommandError::Syntax(_) => error.to_string(),
    NativeCommandParseLimitError: error @ CommandError::ParseLimit(_) => error.to_string(),
}

#[pymethods]
impl CommandRequest {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        command: String,
        cwd: Option<String>,
        env: Vec<(String, String)>,
        env_remove: Vec<String>,
        timeout_seconds: f64,
        max_output_bytes: usize,
        max_head_bytes: usize,
        cancellation: &CommandCancellation,
        owner_tag: Option<String>,
        artifact_path: Option<PathBuf>,
        max_artifact_bytes: u64,
    ) -> PyResult<Self> {
        if !timeout_seconds.is_finite() || !(1.0..=3_600.0).contains(&timeout_seconds) {
            return Err(NativeCommandConfigurationError::new_err(
                "command timeout must be between 1 and 3600 seconds",
            ));
        }
        Ok(Self {
            command,
            cwd,
            env,
            env_remove,
            timeout: Duration::from_secs_f64(timeout_seconds),
            max_output_bytes,
            max_head_bytes,
            cancellation: cancellation.clone(),
            owner_tag,
            artifact: artifact_path.map(|path| OutputArtifact {
                path,
                max_bytes: max_artifact_bytes,
            }),
        })
    }
}

#[pyfunction]
fn execute_command(
    py: Python<'_>,
    workspace: &NativeWorkspace,
    request: &CommandRequest,
) -> PyResult<CommandResult> {
    py.detach(|| execute(&workspace.inner, request.clone()))
        .map_err(to_python_error)
}

#[pyfunction]
fn reap_command_orphans(py: Python<'_>, workspace: &NativeWorkspace) -> PyResult<ReapReport> {
    py.detach(|| reap_orphans(&workspace.inner))
        .map_err(to_python_error)
}

pub(crate) fn register(module: &Bound<'_, PyModule>) -> PyResult<()> {
    register_exports!(module,
        classes [CommandCancellation, CommandRequest, CommandJobRequest, NativeCommandJobs],
        functions [execute_command, reap_command_orphans, parse_command_text]
    );
    add_exceptions(module)
}
