use std::{fs, path::Path};

use ovid_native_core::{Workspace, format_relative_path, resolve_contained_directory};

use crate::workspace::{
    WorkspaceDirectoryEntry, WorkspaceDirectoryRead, WorkspaceDirectoryTreeRead, WorkspaceError,
    directory_tree,
};

pub(crate) fn list_directory(
    workspace: &Workspace,
    path: &str,
    depth: usize,
) -> Result<WorkspaceDirectoryRead, WorkspaceError> {
    let path = workspace.normalize_directory_path(path)?;
    workspace.ensure_open()?;
    if !(1..=2).contains(&depth) {
        return Err(WorkspaceError::Limit(
            "workspace directory depth must be between one and two".to_owned(),
        ));
    }
    let target = resolve_contained_directory(workspace.root(), &path)?;
    let (base, prefix) = if Path::new(&path).is_absolute() {
        (target.as_path(), format!("{}/", path.trim_end_matches('/')))
    } else {
        (workspace.root(), String::new())
    };
    let mut entries = Vec::new();
    let mut truncated = false;
    collect_directory_entries(
        base,
        &prefix,
        &target,
        depth,
        4096,
        &mut entries,
        &mut truncated,
    )?;
    entries.sort_by(|left, right| left.path.cmp(&right.path));

    Ok(WorkspaceDirectoryRead {
        path,
        entries,
        truncated,
    })
}

pub(crate) fn read_directory_tree(
    workspace: &Workspace,
    path: &str,
    depth: usize,
    child_limit: usize,
) -> Result<WorkspaceDirectoryTreeRead, WorkspaceError> {
    if !(1..=4096).contains(&child_limit) {
        return Err(WorkspaceError::Limit(
            "workspace directory child limit must be between one and 4096".to_owned(),
        ));
    }
    let listing = list_directory(workspace, path, depth)?;
    Ok(directory_tree::build_directory_tree(listing, child_limit))
}

fn collect_directory_entries(
    base: &Path,
    prefix: &str,
    directory: &Path,
    depth: usize,
    limit: usize,
    entries: &mut Vec<WorkspaceDirectoryEntry>,
    truncated: &mut bool,
) -> Result<(), WorkspaceError> {
    let reader = fs::read_dir(directory).map_err(|error| {
        WorkspaceError::Read(format!("cannot list workspace directory: {error}"))
    })?;
    let mut children = reader.collect::<Result<Vec<_>, _>>().map_err(|error| {
        WorkspaceError::Read(format!("cannot list workspace directory: {error}"))
    })?;
    children.sort_by_key(std::fs::DirEntry::file_name);
    for child in children {
        if entries.len() == limit {
            *truncated = true;
            return Ok(());
        }
        let target = child.path();
        let metadata = fs::symlink_metadata(&target).map_err(|error| {
            WorkspaceError::Read(format!("cannot inspect workspace entry: {error}"))
        })?;
        let relative = format_relative_path(base, &target)?;
        let file_type = metadata.file_type();
        let kind = if file_type.is_symlink() {
            "symlink"
        } else if metadata.is_dir() {
            "directory"
        } else {
            "file"
        };
        entries.push(WorkspaceDirectoryEntry {
            path: if prefix.is_empty() {
                relative
            } else {
                format!("{prefix}{relative}")
            },
            kind: kind.to_owned(),
            size: metadata.is_file().then_some(metadata.len()),
        });
        if depth > 1 && metadata.is_dir() {
            collect_directory_entries(base, prefix, &target, depth - 1, limit, entries, truncated)?;
            if *truncated {
                return Ok(());
            }
        }
    }
    Ok(())
}
