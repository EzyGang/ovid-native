mod artifact;
#[cfg(test)]
mod tests;

use std::collections::VecDeque;
use std::io::{self, PipeReader, Read};
use std::mem;
use std::path::PathBuf;
use std::sync::{Arc, Condvar, Mutex, MutexGuard, PoisonError};
use std::time::Duration;

use crate::command::{CommandCancellation, CommandError, wait_for_cancellation};

use self::artifact::ArtifactWriter;

/// Merged command output split into a leading head and a trailing tail.
///
/// `head` and `tail` never share a byte and never start or end inside a UTF-8 character that the
/// command printed. `omitted_bytes` counts every printed byte that neither part holds.
/// `artifact_bytes` counts the bytes in the artifact file, 0 when no file was written.
/// `artifact_dropped_bytes` counts the printed bytes after the artifact limit.
/// `artifact_error` holds the reason when the artifact file could not be created or written. The
/// reason holds no path and no output.
/// `open` is true when a writer still held the output at the end of the capture.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct CapturedOutput {
    pub head: String,
    pub tail: String,
    pub omitted_bytes: u64,
    pub artifact_bytes: u64,
    pub artifact_dropped_bytes: u64,
    pub artifact_error: Option<String>,
    pub open: bool,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct OutputArtifact {
    pub path: PathBuf,
    pub max_bytes: u64,
}

/// Merged command output that one reader collects while other threads wait for it.
///
/// The capture keeps at most `output_limit` bytes, the first `head_limit` of them in the head.
/// With an artifact, the full output also goes to the artifact file when it exceeds
/// `output_limit`. A failed write stops the file but not the read, so the command runs to its end
/// and keeps its result.
pub(crate) struct OutputCapture {
    state: Mutex<CaptureState>,
    ended: Condvar,
}

struct CaptureState {
    head: Vec<u8>,
    head_limit: usize,
    tail: VecDeque<u8>,
    tail_limit: usize,
    total: u64,
    spill_after: u64,
    artifact: Option<ArtifactWriter>,
    error: Option<io::Error>,
    closed: bool,
    taken: bool,
}

impl OutputCapture {
    /// Starts a thread that reads `reader` to its end.
    ///
    /// A process that leaves the command scope can hold the output after the shell ends, so the
    /// thread can outlive the command.
    pub(crate) fn start(
        reader: PipeReader,
        head_limit: usize,
        output_limit: usize,
        artifact: Option<OutputArtifact>,
    ) -> Result<Arc<Self>, CommandError> {
        let output = Arc::new(Self::new(head_limit, output_limit, artifact));
        let reading = Arc::clone(&output);
        std::thread::Builder::new()
            .name("ovid-command-output".to_owned())
            .spawn(move || reading.read(reader))
            .map_err(|error| CommandError::Output(error.to_string()))?;
        Ok(output)
    }

    fn new(head_limit: usize, output_limit: usize, artifact: Option<OutputArtifact>) -> Self {
        let tail_limit = output_limit.saturating_sub(head_limit);
        Self {
            state: Mutex::new(CaptureState {
                head: Vec::with_capacity(head_limit),
                head_limit,
                tail: VecDeque::with_capacity(tail_limit),
                tail_limit,
                total: 0,
                spill_after: output_limit.try_into().unwrap_or(u64::MAX),
                artifact: artifact.map(ArtifactWriter::new),
                error: None,
                closed: false,
                taken: false,
            }),
            ended: Condvar::new(),
        }
    }

    /// Reads `reader` to its end or to its first error.
    ///
    /// After `take`, the read continues and drops the bytes, so a writer that still holds the
    /// output never blocks.
    fn read<R>(&self, mut reader: R)
    where
        R: Read,
    {
        let mut chunk = [0u8; 65_536];
        let error = loop {
            match reader.read(&mut chunk) {
                Ok(0) => break None,
                Ok(read) => self.lock().push(&chunk[..read]),
                Err(error) => break Some(error),
            }
        };
        let mut state = self.lock();
        state.error = error;
        state.closed = true;
        drop(state);
        self.ended.notify_all();
    }

    /// Waits at most 250 ms for the end of the output, then ends the capture and returns the
    /// output that the read collected until then.
    ///
    /// A cancellation ends the wait with [`CommandError::Cancelled`].
    pub(crate) async fn finish(
        self: Arc<Self>,
        cancellation: &CommandCancellation,
    ) -> Result<CapturedOutput, CommandError> {
        let waiting = Arc::clone(&self);
        let ended = tokio::task::spawn_blocking(move || {
            let state = waiting.lock();
            let timeout = Duration::from_millis(250);
            let _ = waiting
                .ended
                .wait_timeout_while(state, timeout, |state| !state.closed);
        });
        tokio::select! {
            joined = ended => joined.map_err(|error| CommandError::Output(error.to_string()))?,
            () = wait_for_cancellation(cancellation) => return Err(CommandError::Cancelled),
        }
        self.take()
    }

    fn take(&self) -> Result<CapturedOutput, CommandError> {
        let mut state = self.lock();
        state.taken = true;
        if let Some(error) = state.error.take() {
            return Err(CommandError::Output(error.to_string()));
        }
        let mut head = mem::take(&mut state.head);
        let mut tail = mem::take(&mut state.tail);
        let (artifact_bytes, artifact_dropped_bytes, artifact_error) = match state.artifact.take() {
            Some(writer) => writer.finish(),
            None => (0, 0, None),
        };
        let (total, spill_after, open) = (state.total, state.spill_after, !state.closed);
        drop(state);

        let end = find_head_end(&head);
        if total > spill_after {
            head.truncate(end);
            let start = find_tail_start(tail.make_contiguous());
            tail.drain(..start);
        } else {
            for byte in head.drain(end..).rev() {
                tail.push_front(byte);
            }
        }
        let kept: u64 = (head.len() + tail.len()).try_into().unwrap_or(u64::MAX);
        Ok(CapturedOutput {
            head: String::from_utf8_lossy(&head).into_owned(),
            tail: String::from_utf8_lossy(tail.make_contiguous()).into_owned(),
            omitted_bytes: total.saturating_sub(kept),
            artifact_bytes,
            artifact_dropped_bytes,
            artifact_error,
            open,
        })
    }

    fn lock(&self) -> MutexGuard<'_, CaptureState> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

impl CaptureState {
    fn push(&mut self, bytes: &[u8]) {
        if self.taken {
            return;
        }
        self.total = self
            .total
            .saturating_add(bytes.len().try_into().unwrap_or(u64::MAX));
        if self.total > self.spill_after
            && let Some(writer) = &mut self.artifact
        {
            writer.write(&self.head, &self.tail, bytes);
        }
        let room = self.head_limit.saturating_sub(self.head.len());
        let (head_bytes, tail_bytes) = bytes.split_at(bytes.len().min(room));
        self.head.extend_from_slice(head_bytes);
        let kept = &tail_bytes[tail_bytes.len().saturating_sub(self.tail_limit)..];
        let excess = (self.tail.len() + kept.len()).saturating_sub(self.tail_limit);
        self.tail.drain(..excess);
        self.tail.extend(kept);
    }
}

/// Returns the length of `bytes` without a trailing incomplete UTF-8 character.
pub(super) fn find_head_end(bytes: &[u8]) -> usize {
    let Some((back, lead)) = bytes
        .iter()
        .rev()
        .take(4)
        .enumerate()
        .find(|(_, byte)| !is_continuation(**byte))
    else {
        return bytes.len();
    };
    let width = match lead {
        0xC0..=0xDF => 2,
        0xE0..=0xEF => 3,
        0xF0..=0xF7 => 4,
        _ => 1,
    };
    if width > back + 1 {
        return bytes.len() - back - 1;
    }
    bytes.len()
}

/// Returns the number of leading UTF-8 continuation bytes that a cut left in `bytes`.
pub(super) fn find_tail_start(bytes: &[u8]) -> usize {
    bytes
        .iter()
        .take(3)
        .take_while(|byte| is_continuation(**byte))
        .count()
}

const fn is_continuation(byte: u8) -> bool {
    byte & 0xC0 == 0x80
}
