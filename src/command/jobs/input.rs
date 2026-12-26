use std::io::Write;
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Mutex, PoisonError};
use std::time::Duration;

use crate::command::CommandError;

/// The input of one job.
#[derive(Default)]
pub(super) struct JobInput {
    writer: Arc<Mutex<Option<Box<dyn Write + Send>>>>,
}

impl JobInput {
    pub(super) fn attach(&self, writer: Box<dyn Write + Send>) {
        *self.writer.lock().unwrap_or_else(PoisonError::into_inner) = Some(writer);
    }

    /// Writes `bytes`, or returns an error when `is_running` turns false before the write ends.
    pub(super) fn write<F>(&self, bytes: &[u8], is_running: F) -> Result<(), CommandError>
    where
        F: Fn() -> bool,
    {
        let writer = Arc::clone(&self.writer);
        let bytes = bytes.to_vec();
        let (sender, written) = mpsc::channel();
        // The write blocks while no process reads the input, so the caller must be able to leave it.
        std::thread::Builder::new()
            .name("ovid-command-input".to_owned())
            .spawn(move || sender.send(write_all(&writer, &bytes)))
            .map_err(|error| CommandError::Execution(error.to_string()))?;
        loop {
            match written.recv_timeout(Duration::from_millis(10)) {
                Ok(result) => return result,
                Err(RecvTimeoutError::Timeout) if is_running() => (),
                Err(_) => {
                    return Err(CommandError::Execution(
                        "command job stopped before it read its input".to_owned(),
                    ));
                }
            }
        }
    }

    /// Closes the input. A write that is still blocked keeps the input open until it ends.
    pub(super) fn close(&self) {
        if let Ok(mut writer) = self.writer.try_lock() {
            *writer = None;
        }
    }
}

fn write_all(
    writer: &Mutex<Option<Box<dyn Write + Send>>>,
    bytes: &[u8],
) -> Result<(), CommandError> {
    let mut writer = writer.lock().unwrap_or_else(PoisonError::into_inner);
    let Some(writer) = writer.as_mut() else {
        return Err(CommandError::Execution(
            "command job input is closed".to_owned(),
        ));
    };
    writer
        .write_all(bytes)
        .and_then(|()| writer.flush())
        .map_err(|error| CommandError::Execution(error.to_string()))
}
