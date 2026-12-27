use std::future;
use std::sync::{Mutex, PoisonError};
use std::thread;

use tokio::runtime::{Builder, Handle};
use tokio::sync::oneshot;

use crate::command::{CommandCancellation, CommandError};

/// The most shell tasks of one command at the same time. An endless recursion stops here.
pub(super) const MAX_COMMAND_TASKS: usize = 256;

/// The most shell tasks of all commands of the process at the same time.
///
/// The process also needs threads for its other work. The system limits them to 2,048 for each
/// process on many Macs, and a container often to 1,024. Three commands at their own limit thus
/// leave 1,280 threads on such a Mac and 256 in such a container.
pub(super) const MAX_PROCESS_TASKS: usize = 3 * MAX_COMMAND_TASKS;

/// The stack of a thread that runs a complete shell.
///
/// Each level of a recursive function takes up to 20 KiB, and 75 KiB in a debug build. Both sizes
/// allow more than 1,000 levels. The system adds memory only when the thread uses it.
pub(super) const SHELL_STACK: usize = if cfg!(debug_assertions) { 96 } else { 32 } << 20;

/// Returns the runtime that drives the timers and the process events of every command.
///
/// One thread drives the runtime. No other work runs on this thread, so a blocked shell never
/// delays a timeout. A failed start is not kept, so the next call tries again.
pub(super) fn get_runtime() -> Result<Handle, CommandError> {
    static RUNTIME: Mutex<Option<Handle>> = Mutex::new(None);

    let mut started = RUNTIME.lock().unwrap_or_else(PoisonError::into_inner);
    if let Some(runtime) = &*started {
        return Ok(runtime.clone());
    }
    let runtime = Builder::new_current_thread()
        .enable_all()
        // On Windows, brush reads the output of each command substitution on one of these threads.
        .max_blocking_threads(MAX_PROCESS_TASKS)
        .build()
        .map_err(|error| CommandError::Execution(error.to_string()))?;
    let handle = runtime.handle().clone();
    start_thread("ovid-command-runtime", move || {
        runtime.block_on(future::pending::<()>());
    })?;
    *started = Some(handle.clone());
    Ok(handle)
}

/// Runs `future`, which can block its thread, on a new thread with `stack` bytes until `stop`.
///
/// The receiver fails when the stop drops the future or when the future panics.
pub(super) fn start_task<Fut>(
    stop: CommandCancellation,
    stack: usize,
    future: Fut,
) -> Result<oneshot::Receiver<Fut::Output>, CommandError>
where
    Fut: Future + Send + 'static,
    Fut::Output: Send + 'static,
{
    let runtime = get_runtime()?;
    let (sender, receiver) = oneshot::channel();
    let builder = thread::Builder::new()
        .name("ovid-command".to_owned())
        .stack_size(stack);
    spawn_thread(builder, move || {
        // The stop has priority. Otherwise the end of a stopped process could wake the shell, and
        // the shell would continue with its next command.
        let output = runtime.block_on(async {
            tokio::select! {
                biased;
                () = stop.wait() => None,
                output = future => Some(output),
            }
        });
        if let Some(output) = output {
            let _ = sender.send(output);
            return;
        }
        drop(sender);
        // A Linux child dies with its spawning thread. A task waits for each process that it starts,
        // so only a stopped task can end first. Its processes get `SIGTERM` and at most 500 ms to
        // end, so the thread stays for that time.
        #[cfg(target_os = "linux")]
        thread::sleep(std::time::Duration::from_millis(500));
    })?;
    Ok(receiver)
}

/// Runs `work` on a new thread. The system can refuse a thread, so the start returns an error.
pub(super) fn start_thread<F>(name: &str, work: F) -> Result<(), CommandError>
where
    F: FnOnce() + Send + 'static,
{
    spawn_thread(thread::Builder::new().name(name.to_owned()), work)
}

pub(super) fn spawn_thread<F>(builder: thread::Builder, work: F) -> Result<(), CommandError>
where
    F: FnOnce() + Send + 'static,
{
    builder
        .spawn(work)
        .map(drop)
        .map_err(|error| CommandError::Execution(format!("cannot start a thread: {error}")))
}
