use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Arc;
use std::sync::mpsc::{self, SyncSender};
use std::time::Instant;

use brush_core::openfiles::OpenFile;
use ovid_native_core::Workspace;
use ovid_native_process::{TerminalChild, TerminalOutput, TerminalProcess, TerminalSize};
use tokio::runtime::Handle;
use tokio::sync::oneshot;
use tokio::time;

use crate::command::jobs::job::CommandJob;
use crate::command::jobs::ring::OutputRing;
use crate::command::jobs::types::JobContext;
use crate::command::jobs::{CommandJobRequest, CommandJobSignal};
use crate::command::records::{self, ScopeKind};
use crate::command::runtime::{SHELL_STACK, get_runtime, start_task, start_thread};
use crate::command::shell::{ShellRun, run_shell};
use crate::command::{CommandError, convert_exit_code, convert_output_error};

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
    let runtime = get_runtime()?;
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
    let started = match request.terminal {
        Some(size) => start_terminal(runtime, &job, &request, &cwd, size),
        None => start_shell(runtime, &job, request, cwd),
    };
    if let Err(error) = started {
        // The job can have a part that runs, and no caller knows the job.
        let _ = job.stop(CommandJobSignal::Kill);
        return Err(error);
    }
    Ok(job)
}

fn start_terminal(
    runtime: Handle,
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
    let supervised = Arc::clone(job);
    start_thread("ovid-command-job", move || {
        run_terminal(&runtime, &supervised, command, size, &started);
    })?;
    let output = spawned
        .recv()
        .unwrap_or_else(|error| Err(io::Error::other(error)))
        .map_err(|error| CommandError::Execution(error.to_string()))?;
    start_reader(job, output)
}

fn start_reader<R>(job: &Arc<CommandJob>, output: R) -> Result<(), CommandError>
where
    R: Read + Send + 'static,
{
    let job = Arc::clone(job);
    start_thread("ovid-command-job-output", move || job.read_output(output))
}

fn run_terminal(
    runtime: &Handle,
    job: &CommandJob,
    command: Command,
    size: TerminalSize,
    started: &SyncSender<io::Result<TerminalOutput>>,
) {
    let (hand_over, spawned) = mpsc::channel::<TerminalChild>();
    let (sender, ended) = oneshot::channel();
    // This thread starts before the child, so a child always has a thread that waits for it.
    let waiter = start_thread("ovid-command-job-wait", move || {
        if let Ok(child) = spawned.recv() {
            let _ = sender.send(child.wait());
        }
    });
    if let Err(error) = waiter {
        let _ = started.send(Err(io::Error::other(error.to_string())));
        return;
    }
    match job.scope.spawn_terminal(command, size) {
        Ok(TerminalProcess {
            terminal,
            input,
            output,
            child,
        }) => {
            job.attach(Box::new(input), Some(terminal));
            let _ = hand_over.send(child);
            let _ = started.send(Ok(output));
        }
        Err(error) => {
            let _ = started.send(Err(error));
            return;
        }
    }
    let exited = async move {
        match ended.await {
            Ok(Ok(code)) => JobEnd::Exited(code),
            Ok(Err(error)) => JobEnd::Failed(error.to_string()),
            Err(error) => JobEnd::Failed(error.to_string()),
        }
    };
    job.finish(runtime.block_on(supervise(job, exited)));
}

fn start_shell(
    runtime: Handle,
    job: &Arc<CommandJob>,
    request: CommandJobRequest,
    cwd: PathBuf,
) -> Result<(), CommandError> {
    let (stdin, input) = io::pipe().map_err(convert_output_error)?;
    let (output, stdout) = io::pipe().map_err(convert_output_error)?;
    let shell = ShellRun {
        source: "ovid-native:command-job",
        cwd,
        env: request.env,
        env_remove: request.env_remove,
        stdin: OpenFile::from(stdin),
        stderr: stdout.try_clone().map_err(convert_output_error)?,
        stdout,
    };
    job.attach(Box::new(input), None);

    start_reader(job, output)?;
    // The job keeps its scope, so processes that the command starts in the background still run.
    let execution = run_shell(
        shell,
        request.command,
        Arc::clone(&job.scope),
        job.cancellation.clone(),
    );
    let ended = start_task(job.cancellation.clone(), SHELL_STACK, execution)?;
    let job = Arc::clone(job);
    // The shell can block its thread, so another thread applies the deadline and the cancellation.
    start_thread("ovid-command-job", move || {
        let completion = async {
            match ended.await {
                Ok(Ok(result)) => JobEnd::Exited(convert_exit_code(&result)),
                Ok(Err(error)) => JobEnd::Failed(error.to_string()),
                Err(_) if job.cancellation.is_cancelled() => JobEnd::Stopped,
                Err(_) => JobEnd::Failed("command shell stopped unexpectedly".to_owned()),
            }
        };
        job.finish(runtime.block_on(supervise(&job, completion)));
    })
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
        () = job.cancellation.wait() => JobEnd::Stopped,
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
