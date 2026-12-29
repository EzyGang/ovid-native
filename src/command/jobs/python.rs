use std::time::Duration;

use ovid_native_process::TerminalSize;
use pyo3::prelude::*;

use crate::command::jobs::{
    CommandJobLimits, CommandJobRegistry, CommandJobRequest, CommandJobSignal, CommandJobSnapshot,
};
use crate::command::python::to_python_error;
use crate::command::{CommandCancellation, CommandError};
use crate::workspace::NativeWorkspace;

#[pymethods]
impl CommandJobRequest {
    #[new]
    #[allow(clippy::too_many_arguments)]
    fn new(
        command: String,
        cwd: Option<String>,
        env: Vec<(String, String)>,
        env_remove: Vec<String>,
        timeout_seconds: Option<f64>,
        terminal: Option<(u16, u16)>,
        max_buffer_bytes: usize,
        owner_tag: Option<String>,
    ) -> PyResult<Self> {
        Ok(Self {
            command,
            cwd,
            env,
            env_remove,
            timeout: timeout_seconds.map(convert_timeout).transpose()?,
            terminal: terminal.map(|(cols, rows)| TerminalSize { cols, rows }),
            max_buffer_bytes,
            owner_tag,
        })
    }
}

#[pyclass(frozen)]
pub(in crate::command) struct NativeCommandJobs {
    registry: CommandJobRegistry,
}

#[pymethods]
impl NativeCommandJobs {
    #[new]
    fn new(workspace: &NativeWorkspace) -> Self {
        Self {
            registry: CommandJobRegistry::new(workspace.inner.clone(), CommandJobLimits::default()),
        }
    }

    fn start(&self, py: Python<'_>, request: &CommandJobRequest) -> PyResult<CommandJobSnapshot> {
        py.detach(|| self.registry.start(request.clone()))
            .map_err(to_python_error)
    }

    fn poll(
        &self,
        py: Python<'_>,
        job_id: u64,
        offset: u64,
        strip_ansi: bool,
    ) -> PyResult<CommandJobSnapshot> {
        py.detach(|| self.registry.poll(job_id, offset, strip_ansi))
            .map_err(to_python_error)
    }

    fn write(&self, py: Python<'_>, job_id: u64, data: &str) -> PyResult<()> {
        py.detach(|| self.registry.write(job_id, data.as_bytes()))
            .map_err(to_python_error)
    }

    fn resize(&self, py: Python<'_>, job_id: u64, cols: u16, rows: u16) -> PyResult<()> {
        py.detach(|| self.registry.resize(job_id, TerminalSize { cols, rows }))
            .map_err(to_python_error)
    }

    fn signal(&self, py: Python<'_>, job_id: u64, signal: &str) -> PyResult<()> {
        let signal = CommandJobSignal::parse(signal).map_err(to_python_error)?;
        py.detach(|| self.registry.signal(job_id, signal))
            .map_err(to_python_error)
    }

    fn wait(
        &self,
        py: Python<'_>,
        job_id: u64,
        offset: u64,
        strip_ansi: bool,
        timeout_seconds: f64,
        cancellation: &CommandCancellation,
    ) -> PyResult<CommandJobSnapshot> {
        let timeout = convert_timeout(timeout_seconds)?;
        py.detach(|| {
            self.registry
                .wait(job_id, offset, strip_ansi, timeout, cancellation)
        })
        .map_err(to_python_error)
    }

    fn list_jobs(&self, py: Python<'_>) -> PyResult<Vec<CommandJobSnapshot>> {
        py.detach(|| self.registry.list()).map_err(to_python_error)
    }

    fn close(&self, py: Python<'_>) {
        py.detach(|| self.registry.close());
    }
}

fn convert_timeout(seconds: f64) -> PyResult<Duration> {
    Duration::try_from_secs_f64(seconds)
        .map_err(|error| to_python_error(CommandError::Configuration(error.to_string())))
}
