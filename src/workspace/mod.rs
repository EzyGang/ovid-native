pub(crate) mod change;
mod content;
mod directory_read;
mod directory_tree;
mod error;
mod evidence;
mod file_diff;
mod file_read;
pub(crate) mod journal;
pub(crate) mod line_hash;
pub(crate) mod python;
pub(crate) mod read_ranges;
mod rehydration;
#[cfg(test)]
pub(crate) mod tests;
pub(crate) mod workflows;
mod write;

pub(crate) use change::{EditResult, FileChange, PostEditSource};
pub(crate) use content::{
    WorkspaceBytesRead, WorkspaceDirectoryEntry, WorkspaceDirectoryRead, WorkspaceFileRead,
    WorkspaceTextSerialization, read_content,
};
pub(crate) use directory_read::{list_directory, read_directory_tree};
pub(crate) use directory_tree::{WorkspaceDirectoryTreeLine, WorkspaceDirectoryTreeRead};
pub(crate) use error::WorkspaceError;
pub(crate) use evidence::observe_source_lines;
pub(crate) use file_diff::{DiffRow, DiffRowKind, FileDiff, compute_file_diff, list_replaced_rows};
pub(crate) use file_read::{read_bytes, read_file};
pub(crate) use journal::recover;
pub(crate) use python::NativeWorkspace;
pub(crate) use rehydration::{RehydrationStatus, rehydrate_observation};
pub(crate) use workflows::{resolve_observation, validate_observed_lines};
pub(crate) use write::{
    FileIdentity, create_file, ensure_current_file, link_or_move, move_file_noclobber,
    overwrite_path_atomically, preflight_write, read_file_identity, remove_if_present,
    replace_file, replace_path_atomically, write_synced_temporary,
};
