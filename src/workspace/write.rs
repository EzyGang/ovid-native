use std::fs;
use std::io::{self, ErrorKind, Write};
use std::path::{Path, PathBuf};

use ovid_native_core::{
    Cancellation, NormalizedText, compute_sha256, resolve_contained_file, resolve_new_file,
};
use tempfile::NamedTempFile;

use crate::workspace::WorkspaceError;

#[derive(Debug)]
pub(crate) struct FileIdentity(same_file::Handle);

pub(crate) fn read_file_identity(
    target: &Path,
    relative: &str,
) -> Result<FileIdentity, WorkspaceError> {
    same_file::Handle::from_path(target)
        .map(FileIdentity)
        .map_err(|error| WorkspaceError::Stale(format!("cannot inspect {relative}: {error}")))
}

pub(crate) fn ensure_current_file(
    target: &Path,
    relative: &str,
    expected_sha256: &str,
    expected_identity: &FileIdentity,
) -> Result<(), WorkspaceError> {
    let current = read_file_identity(target, relative)?.0;
    // A move on exFAT gives an empty file another identity.
    let is_empty = || {
        let metadata = current.as_file().metadata();
        metadata.is_ok_and(|metadata| metadata.len() == 0)
    };
    if current != expected_identity.0 && !is_empty() {
        return Err(WorkspaceError::Stale(format!(
            "rewrite target identity changed: {relative}"
        )));
    }

    ensure_current_path(target, relative, expected_sha256)
}

pub(crate) fn preflight_write(
    root: &Path,
    relative: &str,
    expected_sha256: &str,
) -> Result<(), WorkspaceError> {
    prepare_write(root, relative, expected_sha256).map(drop)
}

pub(crate) fn replace_file(
    root: &Path,
    relative: &str,
    expected_sha256: &str,
    contents: &[u8],
    cancellation: &Cancellation,
) -> Result<(), WorkspaceError> {
    if cancellation.is_cancelled() {
        return Err(WorkspaceError::Cancelled);
    }
    let (target, permissions) = prepare_write(root, relative, expected_sha256)?;
    if cancellation.is_cancelled() {
        return Err(WorkspaceError::Cancelled);
    }

    replace_contents(&target, permissions, contents)
        .map_err(|error| WorkspaceError::Write(error.to_string()))
}

pub(crate) fn create_file(
    root: &Path,
    relative: &str,
    contents: &[u8],
    create_parents: bool,
) -> Result<(), WorkspaceError> {
    let target = resolve_new_file(root, relative, create_parents)?;
    let parent = target
        .parent()
        .ok_or_else(|| WorkspaceError::Write(format!("path has no parent: {relative}")))?;
    if create_parents {
        fs::create_dir_all(parent).map_err(|error| {
            WorkspaceError::Write(format!(
                "cannot create parent directories for {relative}: {error}"
            ))
        })?;
    }
    let mut temporary = NamedTempFile::new_in(parent)
        .map_err(|error| WorkspaceError::Write(format!("cannot prepare {relative}: {error}")))?;
    temporary
        .write_all(contents)
        .and_then(|()| temporary.as_file().sync_all())
        .map_err(|error| WorkspaceError::Write(format!("cannot write {relative}: {error}")))?;
    temporary
        .persist_noclobber(&target)
        .map(drop)
        .or_else(|failed| rename_to_free_path(failed.file.path(), &target))
        .map_err(|error| {
            WorkspaceError::Write(format!(
                "cannot commit new workspace file {relative}: {error}"
            ))
        })
}

pub(crate) fn replace_path_atomically(
    target: &Path,
    relative: &str,
    expected_sha256: &str,
    contents: &[u8],
) -> Result<(), WorkspaceError> {
    ensure_current_path(target, relative, expected_sha256)?;
    overwrite_path_atomically(target, relative, contents)
}

pub(crate) fn overwrite_path_atomically(
    target: &Path,
    relative: &str,
    contents: &[u8],
) -> Result<(), WorkspaceError> {
    let permissions = read_permissions(target, relative)?;
    replace_contents(target, permissions, contents)
        .map_err(|error| WorkspaceError::Write(format!("cannot replace {relative}: {error}")))
}

pub(crate) fn move_file_noclobber(
    source: &Path,
    destination: &Path,
    relative: &str,
    destination_relative: &str,
) -> Result<(), WorkspaceError> {
    link_or_move(source, destination).map_err(|error| {
        WorkspaceError::Write(format!(
            "cannot move {relative} to {destination_relative}: {error}"
        ))
    })?;
    remove_if_present(source).map_err(|_| WorkspaceError::PartialCommit {
        landed: vec![destination_relative.to_owned()],
        changes: Vec::new(),
        pending: vec![relative.to_owned()],
    })
}

/// Links a file to a free path. On a disk without hard links, for example exFAT, the file moves there instead.
///
/// A file that exists at the new path stays.
pub(crate) fn link_or_move(source: &Path, destination: &Path) -> io::Result<()> {
    fs::hard_link(source, destination).or_else(|_| rename_to_free_path(source, destination))
}

pub(crate) fn remove_if_present(path: &Path) -> io::Result<()> {
    match fs::remove_file(path) {
        Err(error) if error.kind() != ErrorKind::NotFound => Err(error),
        _ => Ok(()),
    }
}

/// Returns a temporary file in `directory` whose `contents` are on the disk.
pub(crate) fn write_synced_temporary(
    directory: &Path,
    contents: &[u8],
) -> io::Result<NamedTempFile> {
    let mut temporary = NamedTempFile::new_in(directory)?;
    temporary.write_all(contents)?;
    temporary.as_file().sync_all()?;
    Ok(temporary)
}

/// A plain rename replaces an existing file, so an empty file takes the path first.
fn rename_to_free_path(source: &Path, destination: &Path) -> io::Result<()> {
    fs::File::create_new(destination).map(drop)?;
    fs::rename(source, destination).inspect_err(|_| {
        let _ = fs::remove_file(destination);
    })
}

fn ensure_current_path(
    target: &Path,
    relative: &str,
    expected_sha256: &str,
) -> Result<(), WorkspaceError> {
    let current = fs::read(target)
        .map_err(|_| WorkspaceError::Stale(format!("cannot read rewrite target: {relative}")))?;
    if compute_sha256(NormalizedText::decode(current)?.source.as_bytes()) != expected_sha256 {
        return Err(WorkspaceError::Stale(format!(
            "rewrite target changed: {relative}"
        )));
    }
    Ok(())
}

/// Checks the raw bytes of an AST rewrite target, which keeps its disk form.
fn prepare_write(
    root: &Path,
    relative: &str,
    expected_sha256: &str,
) -> Result<(PathBuf, fs::Permissions), WorkspaceError> {
    let target = resolve_contained_file(root, relative)
        .map_err(|_| WorkspaceError::Stale(format!("rewrite target is unavailable: {relative}")))?;
    let contents = fs::read(&target)
        .map_err(|_| WorkspaceError::Stale(format!("cannot read rewrite target: {relative}")))?;
    if compute_sha256(&contents) != expected_sha256 {
        return Err(WorkspaceError::Stale(format!(
            "rewrite target changed: {relative}"
        )));
    }
    let permissions = read_permissions(&target, relative)?;

    Ok((target, permissions))
}

fn read_permissions(target: &Path, relative: &str) -> Result<fs::Permissions, WorkspaceError> {
    fs::metadata(target)
        .map(|metadata| metadata.permissions())
        .map_err(|error| WorkspaceError::Write(format!("cannot inspect {relative}: {error}")))
}

fn replace_contents(
    target: &Path,
    permissions: fs::Permissions,
    contents: &[u8],
) -> io::Result<()> {
    let parent = target
        .parent()
        .ok_or_else(|| io::Error::other("target has no parent directory"))?;
    let temporary = write_synced_temporary(parent, contents)?;
    temporary.as_file().set_permissions(permissions)?;
    temporary.persist(target).map_err(|error| error.error)?;

    Ok(())
}
