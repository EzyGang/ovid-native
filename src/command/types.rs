use std::sync::Arc;
use std::time::Duration;

use brush_core::{ExecutionExitCode, ExecutionResult};
use ovid_native_core::WorkspaceError;
use pyo3::prelude::*;
use tokio::sync::watch;

use crate::command::output::OutputArtifact;
use crate::python_boundary::native_tuples;

#[pyclass(frozen, name = "NativeCommandRequest")]
#[derive(Clone, Debug)]
pub(crate) struct CommandRequest {
    pub command: String,
    pub cwd: Option<String>,
    pub env: Vec<(String, String)>,
    pub env_remove: Vec<String>,
    pub timeout: Duration,
    pub max_output_bytes: usize,
    pub max_head_bytes: usize,
    pub cancellation: CommandCancellation,
    pub owner_tag: Option<String>,
    pub artifact: Option<OutputArtifact>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct CommandResult {
    pub head: String,
    pub tail: String,
    pub omitted_bytes: u64,
    pub artifact_bytes: u64,
    pub artifact_dropped_bytes: u64,
    pub artifact_error: Option<String>,
    /// True when a background process still held the output when the command returned. The
    /// result then does not contain the output that the process prints later.
    pub output_open: bool,
    pub exit_code: Option<i32>,
    pub timed_out: bool,
    pub wall_time_ms: u64,
    /// The workspace revision that the end of the run produced.
    pub workspace_revision: u64,
}

native_tuples! {
    CommandResult {
        head,
        tail,
        omitted_bytes,
        exit_code,
        timed_out,
        wall_time_ms,
        workspace_revision,
        artifact_bytes,
        artifact_dropped_bytes,
        artifact_error,
        output_open,
    }
}

/// A cancellation flag that all clones share. A cancellation wakes every waiter at once.
#[pyclass(frozen, name = "NativeCommandCancellation")]
#[derive(Clone, Debug, Default)]
pub(crate) struct CommandCancellation {
    cancelled: Arc<watch::Sender<bool>>,
}

#[pymethods]
impl CommandCancellation {
    #[new]
    pub(crate) fn new() -> Self {
        Self::default()
    }

    pub(crate) fn cancel(&self) {
        self.cancelled.send_replace(true);
    }
}

impl CommandCancellation {
    pub(crate) fn is_cancelled(&self) -> bool {
        *self.cancelled.borrow()
    }

    pub(crate) async fn wait(&self) {
        // The flag never closes, because this clone holds its sender.
        let _ = self
            .cancelled
            .subscribe()
            .wait_for(|cancelled| *cancelled)
            .await;
    }
}

impl CommandRequest {
    pub(crate) fn validate(&self) -> Result<(), CommandError> {
        validate_input(&self.command, &self.env, &self.env_remove)?;
        if self.timeout < Duration::from_secs(1) || self.timeout > Duration::from_secs(3_600) {
            return Err(CommandError::Configuration(
                "command timeout must be between 1 and 3600 seconds".to_owned(),
            ));
        }
        if self.max_output_bytes == 0 {
            return Err(CommandError::Configuration(
                "command output limit must be positive".to_owned(),
            ));
        }
        if self.max_head_bytes > self.max_output_bytes {
            return Err(CommandError::Configuration(
                "command head limit cannot exceed the output limit".to_owned(),
            ));
        }
        Ok(())
    }
}

/// Checks the command text and environment that every command and command job share.
pub(crate) fn validate_input(
    command: &str,
    env: &[(String, String)],
    env_remove: &[String],
) -> Result<(), CommandError> {
    if command.contains('\0') {
        return Err(CommandError::Configuration(
            "command cannot contain NUL bytes".to_owned(),
        ));
    }
    let invalid_name = |name: &str| name.is_empty() || name.contains('=') || name.contains('\0');
    if env
        .iter()
        .any(|(name, value)| invalid_name(name) || value.contains('\0'))
        || env_remove.iter().any(|name| invalid_name(name))
    {
        return Err(CommandError::Configuration(
            "command environment contains an invalid entry".to_owned(),
        ));
    }
    Ok(())
}

pub(crate) const fn convert_exit_code(result: &ExecutionResult) -> i32 {
    match result.exit_code {
        ExecutionExitCode::Success => 0,
        ExecutionExitCode::GeneralError => 1,
        ExecutionExitCode::InvalidUsage => 2,
        ExecutionExitCode::Unimplemented => 99,
        ExecutionExitCode::CannotExecute => 126,
        ExecutionExitCode::NotFound => 127,
        ExecutionExitCode::Interrupted => 130,
        ExecutionExitCode::BrokenPipe => 141,
        ExecutionExitCode::Custom(code) => code as i32,
    }
}

#[derive(Debug)]
pub(crate) enum CommandError {
    Configuration(String),
    Path(String),
    Execution(String),
    Output(String),
    Cancelled,
    Closed,
    JobLimit(String),
    JobNotFound(u64),
    Syntax(String),
    ParseLimit(String),
}

impl From<WorkspaceError> for CommandError {
    fn from(error: WorkspaceError) -> Self {
        match error {
            WorkspaceError::Closed => Self::Closed,
            error => {
                Self::Configuration(format!("workspace rejected command execution: {error:?}"))
            }
        }
    }
}

impl std::fmt::Display for CommandError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Configuration(message)
            | Self::Path(message)
            | Self::Execution(message)
            | Self::Output(message)
            | Self::JobLimit(message)
            | Self::Syntax(message)
            | Self::ParseLimit(message) => formatter.write_str(message),
            Self::Cancelled => formatter.write_str("command execution cancelled"),
            Self::Closed => formatter.write_str("workspace session is closed"),
            Self::JobNotFound(id) => write!(formatter, "command job {id} does not exist"),
        }
    }
}
