mod change;
mod content;
mod directory_read;
mod directory_tree;
mod error;
mod evidence;
mod file_diff;
mod file_mutations;
mod file_read;
mod hashline;
mod hashline_apply;
mod hashline_block;
mod hashline_locator;
mod hashline_plan;
mod hashline_rejection;
mod hashline_stage;
pub(crate) mod hashline_types;
mod journal;
mod line_hash;
mod patch;
mod patch_commit;
mod patch_plan;
pub(crate) mod python;
mod read_ranges;
mod rehydration;
mod replace;
#[cfg(test)]
mod tests;
mod text_similarity;
mod unified_diff;
mod workflows;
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
pub(crate) use file_diff::{DiffRow, DiffRowKind, FileDiff, compute_file_diff};
pub(crate) use file_mutations::{delete_text_file, move_text_file, write_text_file};
pub(crate) use file_read::{read_bytes, read_file};
pub(crate) use hashline::apply_hashline;
pub(crate) use journal::recover;
pub(crate) use patch::{
    apply_patch_operations, list_patch_paths, parse_apply_patch, parse_structured_patch,
};
pub(crate) use python::NativeWorkspace;
pub(crate) use rehydration::{RehydrationStatus, rehydrate_observation};
pub(crate) use replace::replace_text;
pub(crate) use workflows::{resolve_observation, validate_observed_lines};
pub(crate) use write::{
    FileIdentity, create_file, ensure_current_file, move_file_noclobber, overwrite_path_atomically,
    preflight_write, read_file_identity, replace_file, replace_path_atomically,
    write_synced_temporary,
};
