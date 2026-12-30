use std::fs;
use std::path::{Path, PathBuf};

use crate::workspace::journal::{CrashPoint, is_crash_requested};
use crate::workspace::{
    FileIdentity, WorkspaceError, ensure_current_file, link_or_move, overwrite_path_atomically,
    remove_if_present,
};

pub(crate) struct StagedHashlineFile {
    directory: tempfile::TempDir,
    source: PathBuf,
    original: PathBuf,
    relative: String,
}

impl StagedHashlineFile {
    pub(crate) fn remove(self) -> Result<(), WorkspaceError> {
        match fs::remove_file(&self.source) {
            Ok(()) => Ok(()),
            Err(error) => {
                let message =
                    WorkspaceError::Write(format!("cannot delete {}: {error}", self.relative));
                Err(self.restore_or(message))
            }
        }
    }

    pub(crate) fn move_to(
        self,
        destination: &Path,
        destination_relative: &str,
        replacement: Option<&[u8]>,
    ) -> Result<(), WorkspaceError> {
        let final_source = match replacement {
            Some(bytes) => {
                let final_source = self.directory.path().join("final");
                // The copy keeps the permissions of the source for the new content.
                let prepared = fs::copy(&self.source, &final_source)
                    .map_err(|error| {
                        WorkspaceError::Write(format!(
                            "cannot prepare move to {destination_relative}: {error}"
                        ))
                    })
                    .and_then(|_| {
                        overwrite_path_atomically(&final_source, destination_relative, bytes)
                    });
                if let Err(error) = prepared {
                    return Err(self.restore_or(error));
                }
                final_source
            }
            None => self.source.clone(),
        };
        if let Err(error) = link_or_move(&final_source, destination) {
            let message = WorkspaceError::Write(format!(
                "cannot move {} to {destination_relative}: {error}",
                self.relative
            ));
            return Err(self.restore_or(message));
        }
        if let Err(error) = remove_if_present(&self.source) {
            let rollback = fs::remove_file(destination);
            if rollback.is_ok() {
                let message = WorkspaceError::Write(format!(
                    "cannot remove move source {}: {error}",
                    self.relative
                ));
                return Err(self.restore_or(message));
            }
            let pending = self.relative.clone();
            let _ = self.directory.keep();
            return Err(WorkspaceError::PartialCommit {
                landed: vec![destination_relative.to_owned()],
                pending: vec![pending],
                changes: Vec::new(),
            });
        }
        if final_source != self.source && remove_if_present(&final_source).is_err() {
            let _ = self.directory.keep();
            return Err(WorkspaceError::PartialCommit {
                landed: vec![destination_relative.to_owned()],
                pending: Vec::new(),
                changes: Vec::new(),
            });
        }
        Ok(())
    }

    /// Moves the file back to its path and returns `error`, or names the place where the file stays.
    fn restore_or(self, error: WorkspaceError) -> WorkspaceError {
        if link_or_move(&self.source, &self.original).is_ok() {
            return error;
        }
        let kept = self.directory.keep();
        let staged = Path::new(&self.relative)
            .with_file_name(kept.file_name().unwrap_or_default())
            .join("source");
        WorkspaceError::PartialCommit {
            landed: Vec::new(),
            pending: vec![format!(
                "{} (the file is now {})",
                self.relative,
                staged.display()
            )],
            changes: Vec::new(),
        }
    }
}

/// Moves the file into a `.ovid-hashline-*` directory. A journalled mutation passes the
/// directory name that its record names, so recovery can find the staged original.
///
/// The function takes the identity, because it holds the file open and Windows does not move or
/// delete an open file.
pub(crate) fn stage_hashline_file(
    target: &Path,
    relative: &str,
    expected_sha256: &str,
    expected_identity: FileIdentity,
    staging: Option<&str>,
) -> Result<StagedHashlineFile, WorkspaceError> {
    let parent = target
        .parent()
        .ok_or_else(|| WorkspaceError::Write(format!("path has no parent: {relative}")))?;
    let mut builder = tempfile::Builder::new();
    builder.prefix(staging.unwrap_or(".ovid-hashline-"));
    if staging.is_some() {
        builder.rand_bytes(0);
    }
    let stage_error = |error: std::io::Error| {
        WorkspaceError::Write(format!("cannot stage Hashline source {relative}: {error}"))
    };
    let directory = builder.tempdir_in(parent).map_err(stage_error)?;
    let source = directory.path().join("source");
    fs::rename(target, &source).map_err(stage_error)?;
    if is_crash_requested(CrashPoint::Staged) {
        let _kept = directory.keep();
        panic!("simulated process loss after staging");
    }
    let staged = StagedHashlineFile {
        directory,
        source,
        original: target.to_path_buf(),
        relative: relative.to_owned(),
    };
    if let Err(error) = ensure_current_file(
        &staged.source,
        relative,
        expected_sha256,
        &expected_identity,
    ) {
        return Err(staged.restore_or(error));
    }
    Ok(staged)
}
