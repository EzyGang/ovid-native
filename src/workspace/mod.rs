mod content;
mod directory_read;
mod directory_tree;
#[cfg(test)]
mod directory_tree_tests;
mod error;
mod evidence;
mod file_mutations;
mod file_read;
mod hashline;
mod hashline_apply;
mod hashline_block;
mod hashline_locator;
mod hashline_plan;
mod hashline_stage;
#[cfg(test)]
mod hashline_tests;
pub(crate) mod hashline_types;
mod journal;
#[cfg(test)]
mod journal_tests;
mod line_hash;
#[cfg(test)]
mod observation_tests;
mod patch;
mod patch_commit;
mod patch_plan;
pub(crate) mod python;
mod read_ranges;
mod rehydration;
#[cfg(test)]
mod rehydration_tests;
mod replace;
#[cfg(test)]
mod tests;
mod text_similarity;
mod unified_diff;
#[cfg(test)]
mod workflow_tests;
mod workflows;
mod write;

pub(crate) use content::{
    ReadExtent, WorkspaceBytesRead, WorkspaceDirectoryEntry, WorkspaceDirectoryRead,
    WorkspaceFileRead, WorkspaceTextSerialization, read_content,
};
pub(crate) use directory_read::{list_directory, read_directory_tree};
pub(crate) use directory_tree::{WorkspaceDirectoryTreeLine, WorkspaceDirectoryTreeRead};
pub(crate) use error::WorkspaceError;
pub(crate) use evidence::observe_source_lines;
pub(crate) use file_mutations::{
    create_text_file, delete_text_file, move_text_file, replace_text_file,
};
pub(crate) use file_read::{read_bytes, read_file};
pub(crate) use hashline::apply_hashline;
pub(crate) use journal::recover;
pub(crate) use patch::{apply_patch_operations, parse_apply_patch, parse_structured_patch};
pub(crate) use python::NativeWorkspace;
pub(crate) use rehydration::{RehydrationStatus, rehydrate_observation};
pub(crate) use replace::replace_text;
pub(crate) use workflows::{resolve_observation, validate_observed_lines};
pub(crate) use write::{
    EditResult, FileChange, FileIdentity, PostEditSource, atomic_replace_path, create_file,
    ensure_current_file, file_identity, move_file_noclobber, preflight_write, replace_file,
};
