use std::io::{self, PipeReader, PipeWriter};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Arc;
use std::sync::mpsc::{self, SyncSender};
use std::time::Instant;

use brush_core::{SourceInfo, openfiles::OpenFile};
use ovid_native_core::Workspace;
use ovid_native_process::{TerminalOutput, TerminalProcess, TerminalSize};
use tokio::runtime::Runtime;
use tokio::time;

use crate::command::jobs::CommandJobRequest;
use crate::command::jobs::job::CommandJob;
use crate::command::jobs::ring::OutputRing;
use crate::command::jobs::types::JobContext;
use crate::command::records::{self, ScopeKind};
use crate::command::shell::{build_execution_parameters, create_shell};
use crate::command::{COMMAND_RUNTIME, CommandError, convert_exit_code, wait_for_cancellation};

/// How the first process or the shell of a job ended.
pub(super) enum JobEnd {
    Exited(i32),
    Failed(String),
    TimedOut,
    Stopped,
}

/// Starts a job and the threads that run it and read its output.
pub(super) fn launch(
    id: u64,
    request: CommandJobRequest,
    cwd: PathBuf,
    output: OutputRing,
    workspace: &Workspace,
) -> Result<Arc<CommandJob>, CommandError> {
    let runtime = COMMAND_RUNTIME
        .as_ref()
        .map_err(|error| CommandError::Execution(error.to_string()))?;
    let context = JobContext {
        id,
        deadline: request.timeout.map(|timeout| Instant::now() + timeout),
        workspace: workspace.clone(),
    };
    let job = Arc::new(CommandJob::new(context, output));
    records::track(
        workspace.state_dir(),
        &job.scope,
        ScopeKind::Job,
        request.owner_tag.as_deref(),
        &request.command,
    );
    match request.terminal {
        Some(size) => start_terminal(runtime, &job, &request, &cwd, size)?,
        None => start_shell(runtime, &job, request, cwd)?,
    }
    Ok(job)
}

fn start_terminal(
    runtime: &'static Runtime,
    job: &Arc<CommandJob>,
    request: &CommandJobRequest,
    cwd: &Path,
    size: TerminalSize,
) -> Result<(), CommandError> {
    let mut command = build_shell_command(&request.command)?;
    command.current_dir(cwd);
    for name in &request.env_remove {
        command.env_remove(name);
    }
    command.envs(request.env.iter().map(|(name, value)| (name, value)));
    let (started, spawned) = mpsc::sync_channel(1);
    // A Linux child dies with its spawning thread, so the thread that waits for the child spawns it.
    start_thread(job, move |job| {
        run_terminal(runtime, job, command, size, &started)
    })?;
    let output = spawned
        .recv()
        .unwrap_or_else(|error| Err(io::Error::other(error)))
        .map_err(|error| CommandError::Execution(error.to_string()))?;
    start_thread(job, move |job| job.read_output(output))
}

fn run_terminal(
    runtime: &'static Runtime,
    job: &CommandJob,
    command: Command,
    size: TerminalSize,
    started: &SyncSender<io::Result<TerminalOutput>>,
) {
    let child = match job.scope.spawn_terminal(command, size) {
        Ok(TerminalProcess {
            terminal,
            input,
            output,
            child,
        }) => {
            job.attach(Box::new(input), Some(terminal));
            let _ = started.send(Ok(output));
            child
        }
        Err(error) => {
            let _ = started.send(Err(error));
            return;
        }
    };
    let exited = async move {
        match tokio::task::spawn_blocking(move || child.wait()).await {
            Ok(Ok(code)) => JobEnd::Exited(code),
            Ok(Err(error)) => JobEnd::Failed(error.to_string()),
            Err(error) => JobEnd::Failed(error.to_string()),
        }
    };
    job.finish(runtime.block_on(supervise(job, exited)));
}

fn start_shell(
    runtime: &'static Runtime,
    job: &Arc<CommandJob>,
    request: CommandJobRequest,
    cwd: PathBuf,
) -> Result<(), CommandError> {
    let (stdin, input) = io::pipe().map_err(convert_output_error)?;
    let (output, stdout) = io::pipe().map_err(convert_output_error)?;
    let stderr = stdout.try_clone().map_err(convert_output_error)?;
    job.attach(Box::new(input), None);

    start_thread(job, move |job| job.read_output(output))?;
    let job = Arc::clone(job);
    // Processes that the shell starts in the background outlive the shell, and a Linux child dies
    // with its spawning thread. Runtime threads live as long as the host.
    runtime.spawn(async move {
        let end = run_shell(&job, request, cwd, stdin, stdout, stderr).await;
        job.finish(end);
    });
    Ok(())
}

fn start_thread<F>(job: &Arc<CommandJob>, work: F) -> Result<(), CommandError>
where
    F: FnOnce(&CommandJob) + Send + 'static,
{
    let job = Arc::clone(job);
    std::thread::Builder::new()
        .name(format!("ovid-command-job-{}", job.context.id))
        .spawn(move || work(&job))
        .map(drop)
        .map_err(|error| CommandError::Execution(error.to_string()))
}

async fn run_shell(
    job: &CommandJob,
    request: CommandJobRequest,
    cwd: PathBuf,
    stdin: PipeReader,
    stdout: PipeWriter,
    stderr: PipeWriter,
) -> JobEnd {
    let mut shell = match create_shell(
        &cwd,
        &request.env,
        &request.env_remove,
        Arc::clone(&job.scope),
    )
    .await
    {
        Ok(shell) => shell,
        Err(error) => return JobEnd::Failed(error.to_string()),
    };
    let params = build_execution_parameters(&shell, OpenFile::from(stdin), stdout, stderr);
    let source = SourceInfo::from("ovid-native:command-job");

    let end = {
        let execution = async {
            match shell.run_string(request.command, &source, &params).await {
                Ok(result) => JobEnd::Exited(convert_exit_code(&result)),
                Err(error) => JobEnd::Failed(error.to_string()),
            }
        };
        supervise(job, execution).await
    };
    // The job keeps its scope, so processes that the command starts in the background still run.
    drop((params, shell));
    end
}

async fn supervise<Fut>(job: &CommandJob, completion: Fut) -> JobEnd
where
    Fut: Future<Output = JobEnd>,
{
    let deadline = async {
        match job.context.deadline {
            Some(deadline) => time::sleep_until(deadline.into()).await,
            None => std::future::pending().await,
        }
    };
    tokio::select! {
        end = completion => end,
        () = deadline => JobEnd::TimedOut,
        () = wait_for_cancellation(&job.cancellation) => JobEnd::Stopped,
    }
}

#[cfg(windows)]
fn build_shell_command(command_text: &str) -> Result<Command, CommandError> {
    use std::os::windows::process::CommandExt;

    let shell = std::env::var_os("ComSpec").ok_or_else(|| {
        CommandError::Configuration("terminal jobs need the ComSpec variable".to_owned())
    })?;
    let mut command = Command::new(shell);
    command.raw_arg(format!("/d /s /c \"{command_text}\""));
    Ok(command)
}

#[cfg(unix)]
fn build_shell_command(command_text: &str) -> Result<Command, CommandError> {
    let mut command = Command::new("/bin/sh");
    command.arg("-c").arg(command_text);
    Ok(command)
}

fn convert_output_error(error: io::Error) -> CommandError {
    CommandError::Output(error.to_string())
}
