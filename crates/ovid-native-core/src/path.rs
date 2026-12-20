use std::fs;
use std::path::{Path, PathBuf};

use crate::WorkspaceError;
use crate::path_identity::validate_relative;

pub(crate) fn resolve_canonical_root(value: &str) -> Result<PathBuf, WorkspaceError> {
    if value.contains('\0') {
        return Err(WorkspaceError::Configuration(
            "workspace root contains a NUL byte".to_owned(),
        ));
    }

    let root = Path::new(value).canonicalize().map_err(|error| {
        WorkspaceError::Configuration(format!("cannot resolve workspace root: {error}"))
    })?;
    if !root.is_dir() {
        return Err(WorkspaceError::Configuration(
            "workspace root must be a directory".to_owned(),
        ));
    }

    Ok(root)
}

/// Returns `path` relative to `root` with `/` separators, or [`WorkspaceError::Path`].
pub fn format_relative_path(root: &Path, path: &Path) -> Result<String, WorkspaceError> {
    let relative = path.strip_prefix(root).map_err(|_| {
        WorkspaceError::Path("workspace scanner returned an external path".to_owned())
    })?;

    Ok(relative
        .components()
        .map(|component| component.as_os_str().to_string_lossy())
        .collect::<Vec<_>>()
        .join("/"))
}

/// Resolves an existing regular file for a path from [`Workspace::normalize_path`].
///
/// A relative path must stay below the canonical `root`, and no component may be a symbolic
/// link. An absolute path resolves through symbolic links with no containment rule. Returns
/// [`WorkspaceError::Path`] for each other case.
///
/// [`Workspace::normalize_path`]: crate::Workspace::normalize_path
pub fn resolve_contained_file(root: &Path, path: &str) -> Result<PathBuf, WorkspaceError> {
    resolve_contained_type(root, path, fs::Metadata::is_file, "regular file")
}

/// Resolves an existing directory with the rules of [`resolve_contained_file`].
pub fn resolve_contained_directory(root: &Path, path: &str) -> Result<PathBuf, WorkspaceError> {
    resolve_contained_type(root, path, fs::Metadata::is_dir, "directory")
}

/// Resolves a file that does not exist yet for a path from [`Workspace::normalize_path`].
///
/// For a relative path, each existing parent must be a directory and not a symbolic link. An
/// absolute path needs a parent directory and follows symbolic links. A missing parent is allowed
/// only when `create_parents` is `true`. Returns [`WorkspaceError::Write`] when the path exists
/// and [`WorkspaceError::Path`] for each other failure.
///
/// [`Workspace::normalize_path`]: crate::Workspace::normalize_path
pub fn resolve_new_file(
    root: &Path,
    path: &str,
    create_parents: bool,
) -> Result<PathBuf, WorkspaceError> {
    let outside = Path::new(path).is_absolute();
    if !outside {
        validate_relative(path)?;
    }
    let target = root.join(path);
    if fs::symlink_metadata(&target).is_ok() {
        return Err(WorkspaceError::Write(format!(
            "path already exists: {path}"
        )));
    }
    let parent = target
        .parent()
        .ok_or_else(|| WorkspaceError::Path(format!("path has no parent: {path}")))?;
    if !outside {
        validate_new_parent(root, parent, path, create_parents)?;
        return Ok(target);
    }

    match fs::metadata(parent) {
        Ok(metadata) if metadata.is_dir() => Ok(target),
        Ok(_) => Err(WorkspaceError::Path(format!(
            "parent is not a directory: {path}"
        ))),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound && create_parents => Ok(target),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Err(WorkspaceError::Path(
            format!("parent directory does not exist: {path}"),
        )),
        Err(error) => Err(WorkspaceError::Path(format!(
            "cannot inspect the parent of {path}: {error}"
        ))),
    }
}

fn resolve_contained_type(
    root: &Path,
    path: &str,
    matches: fn(&fs::Metadata) -> bool,
    kind: &str,
) -> Result<PathBuf, WorkspaceError> {
    let target = if Path::new(path).is_absolute() {
        Path::new(path)
            .canonicalize()
            .map_err(|error| WorkspaceError::Path(format!("cannot resolve {path}: {error}")))?
    } else {
        resolve_contained_entry(root, path)?
    };
    if !fs::metadata(&target).is_ok_and(|metadata| matches(&metadata)) {
        return Err(WorkspaceError::Path(format!(
            "path is not a {kind}: {path}"
        )));
    }
    Ok(target)
}

fn resolve_contained_entry(root: &Path, relative: &str) -> Result<PathBuf, WorkspaceError> {
    validate_relative(relative)?;
    let joined = root.join(relative);
    reject_symlink_components(root, &joined, relative)?;
    let target = joined
        .canonicalize()
        .map_err(|error| WorkspaceError::Path(format!("cannot resolve {relative}: {error}")))?;
    if !target.starts_with(root) {
        return Err(WorkspaceError::Path(format!(
            "path resolves outside the workspace: {relative}"
        )));
    }

    Ok(target)
}

fn reject_symlink_components(
    root: &Path,
    target: &Path,
    relative: &str,
) -> Result<(), WorkspaceError> {
    let mut current = root.to_path_buf();
    for component in target
        .strip_prefix(root)
        .map_err(|_| {
            WorkspaceError::Path(format!("path resolves outside the workspace: {relative}"))
        })?
        .components()
    {
        current.push(component);
        let metadata = fs::symlink_metadata(&current)
            .map_err(|error| WorkspaceError::Path(format!("cannot inspect {relative}: {error}")))?;
        if metadata.file_type().is_symlink() {
            return Err(WorkspaceError::Path(format!(
                "workspace paths cannot traverse symlinks: {relative}"
            )));
        }
    }

    Ok(())
}

fn validate_new_parent(
    root: &Path,
    parent: &Path,
    relative: &str,
    create_parents: bool,
) -> Result<(), WorkspaceError> {
    let mut current = root.to_path_buf();
    for component in parent
        .strip_prefix(root)
        .map_err(|_| {
            WorkspaceError::Path(format!("path resolves outside the workspace: {relative}"))
        })?
        .components()
    {
        current.push(component);
        match fs::symlink_metadata(&current) {
            Ok(metadata) if metadata.file_type().is_symlink() => {
                return Err(WorkspaceError::Path(format!(
                    "workspace paths cannot traverse symlinks: {relative}"
                )));
            }
            Ok(metadata) if !metadata.is_dir() => {
                return Err(WorkspaceError::Path(format!(
                    "workspace parent is not a directory: {relative}"
                )));
            }
            Ok(_) => (),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound && create_parents => {
                return Ok(());
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                return Err(WorkspaceError::Path(format!(
                    "workspace parent does not exist: {relative}"
                )));
            }
            Err(error) => {
                return Err(WorkspaceError::Path(format!(
                    "cannot inspect workspace parent {relative}: {error}"
                )));
            }
        }
    }

    Ok(())
}
