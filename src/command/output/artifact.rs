use std::collections::VecDeque;
use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::path::PathBuf;

use crate::command::output::OutputArtifact;

/// Writer of the artifact file that keeps the full output of one command.
pub(super) struct ArtifactWriter {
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

impl ArtifactWriter {
    pub(super) fn new(artifact: OutputArtifact) -> Self {
        Self {
            state: ArtifactState::Pending(artifact.path),
            remaining: artifact.max_bytes,
            written: 0,
            dropped: 0,
        }
    }

    /// Appends `bytes`. The first call creates the file and writes the buffered `head` and `tail`
    /// first, because they hold every earlier byte while the output fits the output limit.
    pub(super) fn write(&mut self, head: &[u8], tail: &VecDeque<u8>, bytes: &[u8]) {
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

    /// Returns the bytes in the file, the bytes after its limit, and the reason of a failed write.
    pub(super) fn finish(self) -> (u64, u64, Option<String>) {
        let error = match self.state {
            ArtifactState::Pending(_) | ArtifactState::Open(_) => None,
            ArtifactState::Failed(error) => {
                Some(format!("cannot write the command output file: {error}"))
            }
        };
        (self.written, self.dropped, error)
    }
}
