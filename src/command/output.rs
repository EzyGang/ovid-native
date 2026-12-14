#[cfg(test)]
mod tests;

use std::collections::VecDeque;
use std::fs::{File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::PathBuf;

use crate::command::CommandError;

/// Merged command output split into a leading head and a trailing tail.
///
/// `head` and `tail` never share a byte and never start or end inside a UTF-8 character that the
/// command printed. `omitted_bytes` counts every printed byte that neither part holds.
/// `artifact_bytes` counts the bytes in the artifact file, 0 when no file was written.
/// `artifact_dropped_bytes` counts the printed bytes after the artifact limit.
/// `artifact_error` holds the reason when the artifact file could not be created or written. The
/// reason holds no path and no output.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct CapturedOutput {
    pub head: String,
    pub tail: String,
    pub omitted_bytes: u64,
    pub artifact_bytes: u64,
    pub artifact_dropped_bytes: u64,
    pub artifact_error: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct OutputArtifact {
    pub path: PathBuf,
    pub max_bytes: u64,
}

/// Reads `reader` to its end and keeps at most `output_limit` bytes, the first `head_limit` of them
/// in the head.
///
/// With an `artifact`, the full output also goes to the artifact file when it exceeds
/// `output_limit`. A failed write stops the file but not the read, so the command runs to its end
/// and keeps its result.
pub(crate) fn capture<R>(
    reader: R,
    head_limit: usize,
    output_limit: usize,
    artifact: Option<OutputArtifact>,
) -> Result<CapturedOutput, CommandError>
where
    R: Read,
{
    let mut writer = artifact.map(ArtifactWriter::new);
    let (mut head, mut tail, total) =
        read_parts(reader, head_limit, output_limit, writer.as_mut())?;
    let (artifact_bytes, artifact_dropped_bytes, artifact_error) = match writer {
        Some(writer) => writer.finish(),
        None => (0, 0, None),
    };

    let end = find_head_end(&head);
    if total > output_limit.try_into().unwrap_or(u64::MAX) {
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
    })
}

struct ArtifactWriter {
    state: ArtifactState,
    remaining: u64,
    written: u64,
    dropped: u64,
}

enum ArtifactState {
    Pending(PathBuf),
    Open(File),
    Failed(io::Error),
}

fn read_parts<R>(
    mut reader: R,
    head_limit: usize,
    output_limit: usize,
    mut artifact: Option<&mut ArtifactWriter>,
) -> Result<(Vec<u8>, VecDeque<u8>, u64), CommandError>
where
    R: Read,
{
    let tail_limit = output_limit.saturating_sub(head_limit);
    let spill_after: u64 = output_limit.try_into().unwrap_or(u64::MAX);
    let mut head = Vec::with_capacity(head_limit);
    let mut tail = VecDeque::with_capacity(tail_limit);
    let mut total = 0u64;
    let mut chunk = [0u8; 65_536];
    loop {
        let read = reader
            .read(&mut chunk)
            .map_err(|error| CommandError::Output(error.to_string()))?;
        if read == 0 {
            return Ok((head, tail, total));
        }
        total = total.saturating_add(read.try_into().unwrap_or(u64::MAX));
        if total > spill_after
            && let Some(writer) = artifact.as_deref_mut()
        {
            writer.write(&head, &tail, &chunk[..read]);
        }
        let (head_bytes, tail_bytes) =
            chunk[..read].split_at(read.min(head_limit.saturating_sub(head.len())));
        head.extend_from_slice(head_bytes);
        let kept = &tail_bytes[tail_bytes.len().saturating_sub(tail_limit)..];
        tail.drain(..(tail.len() + kept.len()).saturating_sub(tail_limit));
        tail.extend(kept);
    }
}

impl ArtifactWriter {
    fn new(artifact: OutputArtifact) -> Self {
        Self {
            state: ArtifactState::Pending(artifact.path),
            remaining: artifact.max_bytes,
            written: 0,
            dropped: 0,
        }
    }

    /// Appends `bytes`. The first call creates the file and writes the buffered `head` and `tail`
    /// first, because they hold every earlier byte while the output fits the output limit.
    fn write(&mut self, head: &[u8], tail: &VecDeque<u8>, bytes: &[u8]) {
        if let ArtifactState::Pending(path) = &self.state {
            let mut options = OpenOptions::new();
            options.write(true).create_new(true);
            #[cfg(unix)]
            std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
            self.state = match options.open(path) {
                Ok(file) => ArtifactState::Open(file),
                Err(error) => ArtifactState::Failed(error),
            };
            let (front, back) = tail.as_slices();
            for part in [head, front, back] {
                self.append(part);
            }
        }
        self.append(bytes);
    }

    fn append(&mut self, bytes: &[u8]) {
        let ArtifactState::Open(file) = &mut self.state else {
            return;
        };
        let length: u64 = bytes.len().try_into().unwrap_or(u64::MAX);
        let kept = length.min(self.remaining);
        let end = usize::try_from(kept).unwrap_or(bytes.len());
        if let Err(error) = file.write_all(&bytes[..end]) {
            self.state = ArtifactState::Failed(error);
            return;
        }
        self.remaining -= kept;
        self.written += kept;
        self.dropped += length - kept;
    }

    fn finish(self) -> (u64, u64, Option<String>) {
        let error = match self.state {
            ArtifactState::Pending(_) | ArtifactState::Open(_) => None,
            ArtifactState::Failed(error) => {
                Some(format!("cannot write the command output file: {error}"))
            }
        };
        (self.written, self.dropped, error)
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
