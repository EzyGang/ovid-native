use std::future;
use std::io::{PipeWriter, Write};
use std::sync::{Arc, Mutex, PoisonError};

use brush_core::{ErrorKind, extensions::TaskSpawner, tasks::TaskHandle};
use tokio::sync::{Semaphore, oneshot};

use crate::command::runtime::{MAX_COMMAND_TASKS, MAX_PROCESS_TASKS, SHELL_STACK, start_task};
use crate::command::{CommandCancellation, CommandError};

/// Runs every concurrent task of one shell, for example a subshell or a background list, until
/// the stop of the command.
///
/// Builtins block their thread, so each task has a thread of its own. A task above
/// [`MAX_COMMAND_TASKS`] or [`MAX_PROCESS_TASKS`] fails at once. It never waits for a free place,
/// because the tasks that have the places can wait for it.
#[derive(Clone)]
pub(super) struct ScopedSpawner {
    stop: CommandCancellation,
    places: Arc<Semaphore>,
    /// Receives the reason of the first task that did not start.
    report: Arc<Mutex<Option<PipeWriter>>>,
}

impl ScopedSpawner {
    pub(super) fn new(stop: CommandCancellation, report: Option<PipeWriter>) -> Self {
        Self {
            stop,
            places: Arc::new(Semaphore::new(MAX_COMMAND_TASKS)),
            report: Arc::new(Mutex::new(report)),
        }
    }

    fn start<F>(&self, future: F) -> Result<oneshot::Receiver<F::Output>, CommandError>
    where
        F: Future + Send + 'static,
        F::Output: Send + 'static,
    {
        static PROCESS_PLACES: Semaphore = Semaphore::const_new(MAX_PROCESS_TASKS);

        let command_place = Arc::clone(&self.places).try_acquire_owned().map_err(|_| {
            CommandError::Execution(format!(
                "a command can run at most {MAX_COMMAND_TASKS} shell tasks at the same time"
            ))
        })?;
        let process_place = PROCESS_PLACES.try_acquire().map_err(|_| {
            CommandError::Execution(format!(
                "all commands can run at most {MAX_PROCESS_TASKS} shell tasks at the same time"
            ))
        })?;
        // Linux can refuse to start a process while the threads of the host have too much stack
        // together. A command can have many tasks, so each task has less than the shell.
        start_task(self.stop.clone(), SHELL_STACK / 4, async move {
            let _places = (command_place, process_place);
            future.await
        })
    }

    /// Writes `error` to the output of the command. The shell can hide the error of a task, for
    /// example in the expansion of a prompt, and a recursion can repeat it many times.
    fn report(&self, error: &CommandError) {
        let mut report = self.report.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some(mut output) = report.take() {
            let _ = writeln!(output, "ovid-native: {error}");
        }
    }
}

impl Default for ScopedSpawner {
    fn default() -> Self {
        Self::new(CommandCancellation::new(), None)
    }
}

impl TaskSpawner for ScopedSpawner {
    fn spawn<F>(&self, future: F) -> TaskHandle<F::Output>
    where
        F: Future + Send + 'static,
        F::Output: Send + 'static,
    {
        let started = self.start(future).map_err(|error| {
            self.report(&error);
            ErrorKind::TaskError(error.to_string().into())
        });
        TaskHandle::from_future(async move {
            started?
                .await
                .map_err(|_| ErrorKind::TaskError("the shell task stopped".into()).into())
        })
    }

    fn spawn_blocking<F>(
        &self,
        future: F,
    ) -> impl Future<Output = TaskHandle<F::Output>> + Send + use<F>
    where
        F: Future + Send + 'static,
        F::Output: Send + Sync + 'static,
    {
        future::ready(self.spawn(future))
    }
}
