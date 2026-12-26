mod jobs;
mod launcher;
mod output;
mod parse;
mod python;
mod records;
mod shell;
mod spawner;
#[cfg(test)]
mod tests;
mod types;

use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Arc, LazyLock};
use std::time::{Duration, Instant};

use brush_core::{ExecutionResult, openfiles};
use ovid_native_core::Workspace;
use ovid_native_process::ProcessScope;
use tokio::runtime::Runtime;
use tokio::task::JoinHandle;
use tokio::time;

use crate::command::output::{CapturedOutput, OutputCapture};
use crate::command::records::ScopeKind;
use crate::command::shell::{ShellRun, run_shell};

pub(crate) use python::register;
pub(crate) use types::{
    CommandCancellation, CommandError, CommandRequest, CommandResult, convert_exit_code,
};

pub(crate) fn execute(
    workspace: &Workspace,
    request: CommandRequest,
) -> Result<CommandResult, CommandError> {
    request.validate()?;
    workspace
        .ensure_open()
        .map_err(CommandError::from_workspace)?;
    let cwd = resolve_cwd(workspace.root(), request.cwd.as_deref())?;
    let started = Instant::now();
    let finished = run(request, cwd, workspace.state_dir());
    // The command can write files on every path out of the run, so each end marks the workspace.
    let workspace_revision = workspace.mark_changed();
    let (result, output) = finished?;

    Ok(CommandResult {
        head: output.head,
        tail: output.tail,
        omitted_bytes: output.omitted_bytes,
        artifact_bytes: output.artifact_bytes,
        artifact_dropped_bytes: output.artifact_dropped_bytes,
        artifact_error: output.artifact_error,
        output_open: output.open,
        exit_code: result.as_ref().map(convert_exit_code),
        timed_out: result.is_none(),
        wall_time_ms: started.elapsed().as_millis().try_into().unwrap_or(u64::MAX),
        workspace_revision,
    })
}

static COMMAND_RUNTIME: LazyLock<io::Result<Runtime>> = LazyLock::new(|| {
    let mut builder = tokio::runtime::Builder::new_multi_thread();
    builder.thread_name("ovid-command").enable_all();
    // Each shell, subshell and background list has its own blocking thread. A background list waits
    // for the threads of its commands, so a script with many lists needs many threads.
    builder.max_blocking_threads(2_048);
    // A Linux child dies with its spawning thread, and every spawning thread is a blocking thread.
    // An idle blocking thread therefore never exits on Linux.
    #[cfg(target_os = "linux")]
    builder.thread_keep_alive(Duration::MAX);
    builder.build()
});

/// Runs the command in a shell on another thread. The result is `None` after the timeout.
///
/// The shell can block its thread in a system call that nothing ends. The calling thread therefore
/// waits for the timeout and the cancellation, and leaves a shell that does not stop.
fn run(
    request: CommandRequest,
    cwd: PathBuf,
    state_dir: Option<&Path>,
) -> Result<(Option<ExecutionResult>, CapturedOutput), CommandError> {
    let runtime = COMMAND_RUNTIME
        .as_ref()
        .map_err(|error| CommandError::Execution(error.to_string()))?;
    let (reader, stdout) = io::pipe().map_err(convert_output_error)?;
    let shell = ShellRun {
        source: "ovid-native:command",
        cwd,
        env: request.env,
        env_remove: request.env_remove,
        stdin: openfiles::null().map_err(|error| CommandError::Output(error.to_string()))?,
        stderr: stdout.try_clone().map_err(convert_output_error)?,
        stdout,
    };
    let output = OutputCapture::start(
        reader,
        request.max_head_bytes,
        request.max_output_bytes,
        request.artifact,
    )?;
    let scope = Arc::new(ProcessScope::default());
    records::track(
        state_dir,
        &scope,
        ScopeKind::Command,
        request.owner_tag.as_deref(),
        &request.command,
    );
    let stop = CommandCancellation::new();
    let execution = run_shell(shell, request.command, Arc::clone(&scope), stop.clone());
    // A Linux child dies with its spawning thread, so the shell runs on a runtime thread.
    let mut ended = runtime.spawn_blocking(move || runtime.block_on(execution));

    let result = runtime.block_on(wait_for_shell(
        &mut ended,
        request.timeout,
        &request.cancellation,
    ));
    stop.cancel();
    let stopped = records::terminate(&scope, Duration::from_millis(500));
    if !ended.is_finished() {
        let _ = runtime.block_on(async { time::timeout(Duration::from_millis(250), ended).await });
    }
    stopped.map_err(|error| CommandError::Execution(error.to_string()))?;
    let result = result?;
    let output = runtime.block_on(output.finish(&request.cancellation))?;
    Ok((result, output))
}

/// Waits for the end of the shell and returns `None` after `timeout`.
async fn wait_for_shell(
    ended: &mut JoinHandle<Option<Result<ExecutionResult, CommandError>>>,
    timeout: Duration,
    cancellation: &CommandCancellation,
) -> Result<Option<ExecutionResult>, CommandError> {
    tokio::select! {
        ended = ended => ended
            .map_err(|error| CommandError::Execution(error.to_string()))?
            .transpose(),
        () = cancellation.wait() => Err(CommandError::Cancelled),
        () = time::sleep(timeout) => Ok(None),
    }
}

fn resolve_cwd(root: &Path, requested: Option<&str>) -> Result<PathBuf, CommandError> {
    let requested = Path::new(requested.unwrap_or("."));
    let candidate = if requested.is_absolute() {
        requested.to_path_buf()
    } else {
        root.join(requested)
    };
    let resolved = candidate
        .canonicalize()
        .map_err(|error| CommandError::Path(format!("cannot resolve command cwd: {error}")))?;
    if !resolved.is_dir() {
        return Err(CommandError::Path(
            "command cwd is not a directory".to_owned(),
        ));
    }
    Ok(dunce::simplified(&resolved).to_path_buf())
}

fn convert_output_error(error: io::Error) -> CommandError {
    CommandError::Output(error.to_string())
}
