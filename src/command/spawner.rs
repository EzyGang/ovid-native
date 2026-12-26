use std::future;

use brush_core::{ErrorKind, extensions::TaskSpawner, tasks::TaskHandle};
use tokio::runtime::Handle;

use crate::command::CommandCancellation;

/// Runs every concurrent task of one shell, for example a subshell or a background list, until
/// `stop`.
///
/// Builtins block their thread, so each task has a thread of its own. The tasks never use the
/// workers of the runtime, because the timeout of every command needs these workers.
#[derive(Clone, Default)]
pub(super) struct ScopedSpawner {
    pub stop: CommandCancellation,
}

/// Runs `future` to its end, or drops it and returns `None` after `stop`.
///
/// The stop has no effect while `future` blocks its thread.
pub(super) async fn run_until_stopped<Fut>(
    stop: &CommandCancellation,
    future: Fut,
) -> Option<Fut::Output>
where
    Fut: Future,
{
    // The stop has priority. Otherwise the end of a stopped process could wake the shell, and the
    // shell would continue with its next command.
    tokio::select! {
        biased;
        () = stop.wait() => None,
        output = future => Some(output),
    }
}

impl TaskSpawner for ScopedSpawner {
    fn spawn<F>(&self, future: F) -> TaskHandle<F::Output>
    where
        F: Future + Send + 'static,
        F::Output: Send + 'static,
    {
        let stop = self.stop.clone();
        let task = tokio::task::spawn_blocking(move || {
            Handle::current().block_on(run_until_stopped(&stop, future))
        });
        TaskHandle::from_future(async move {
            task.await
                .map_err(|error| ErrorKind::TaskError(Box::new(error)))?
                .ok_or_else(|| ErrorKind::TaskError("the command stopped".into()).into())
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
