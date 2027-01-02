use std::{
    fmt, fs,
    path::{Path, PathBuf},
};

use ignore::DirEntry;

use crate::path::format_relative_path;
use crate::selection::{Selection, is_explicitly_selected_file, is_selected};
use crate::{MetadataLevel, ScanFileKind, WorkspaceEntry, WorkspaceError, WorkspaceFileType};

pub(super) struct ScanCandidate {
    entry: DirEntry,
    relative: String,
    file_type: WorkspaceFileType,
    followed_metadata: Option<fs::Metadata>,
}

impl ScanCandidate {
    pub(super) fn select(
        root: &Path,
        entry: DirEntry,
        selections: &[Selection],
        requested_kind: ScanFileKind,
    ) -> Result<Option<Self>, WorkspaceError> {
        let relative = format_relative_path(root, entry.path())?;
        if relative.is_empty() || !is_selected(&relative, selections) {
            return Ok(None);
        }
        let native_file_type = entry.file_type().ok_or_else(|| {
            WorkspaceError::Path(format!("cannot classify workspace path {relative}"))
        })?;
        let is_symlink = native_file_type.is_symlink();
        if is_symlink && !is_explicitly_selected_file(&relative, selections) {
            return Ok(None);
        }
        let followed_metadata = is_symlink
            .then(|| fs::metadata(entry.path()))
            .transpose()
            .map_err(|error| {
                WorkspaceError::Path(format!("cannot inspect workspace path {relative}: {error}"))
            })?;
        let followed_type = followed_metadata
            .as_ref()
            .map_or(native_file_type, fs::Metadata::file_type);
        let file_type = if followed_type.is_file() && requested_kind != ScanFileKind::Directories {
            WorkspaceFileType::File
        } else if followed_type.is_dir() && requested_kind != ScanFileKind::Files {
            WorkspaceFileType::Directory
        } else {
            return Ok(None);
        };
        Ok(Some(Self {
            entry,
            relative,
            file_type,
            followed_metadata,
        }))
    }

    pub(super) fn resolve_identity(&self, root: &Path) -> Result<PathBuf, WorkspaceError> {
        if self.followed_metadata.is_none() {
            return Ok(self.entry.path().to_path_buf());
        }
        let canonical = self.entry.path().canonicalize().map_err(|error| {
            WorkspaceError::Path(format!(
                "cannot resolve workspace path {}: {error}",
                self.relative
            ))
        })?;
        if !canonical.starts_with(root) {
            return Err(WorkspaceError::Path(format!(
                "path resolves outside the workspace: {}",
                self.relative
            )));
        }
        Ok(canonical)
    }

    pub(super) fn into_entry(self, level: MetadataLevel) -> Result<WorkspaceEntry, WorkspaceError> {
        let inspect = |error: &dyn fmt::Display| {
            WorkspaceError::Path(format!(
                "cannot inspect workspace path {}: {error}",
                self.relative
            ))
        };
        let metadata = match (self.followed_metadata, self.file_type, level) {
            (Some(metadata), _, _) => Some(metadata),
            (None, _, MetadataLevel::Minimal)
            | (None, WorkspaceFileType::Directory, MetadataLevel::Size) => None,
            (None, WorkspaceFileType::File, _) => {
                Some(self.entry.metadata().map_err(|error| inspect(&error))?)
            }
            // On Windows, a directory listing can keep older metadata for a directory whose
            // children changed. The scan thus reads directory metadata from the directory.
            (None, WorkspaceFileType::Directory, MetadataLevel::Full) => {
                Some(fs::symlink_metadata(self.entry.path()).map_err(|error| inspect(&error))?)
            }
        };
        let size = metadata
            .as_ref()
            .filter(|_| {
                level != MetadataLevel::Minimal && self.file_type == WorkspaceFileType::File
            })
            .map(fs::Metadata::len);
        let modified = metadata
            .filter(|_| level == MetadataLevel::Full)
            .and_then(|metadata| metadata.modified().ok());
        Ok(WorkspaceEntry {
            path: self.entry.into_path(),
            relative: self.relative,
            file_type: self.file_type,
            size,
            modified,
        })
    }
}
