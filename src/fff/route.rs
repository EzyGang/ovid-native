use std::collections::HashSet;
use std::fs;
use std::ops::ControlFlow;
use std::path::Path;

use fff_search::glob_detect::has_wildcards;
use ovid_native_core::{
    MetadataLevel, ScanFileKind, ScanOrder, ScanRequest, ScanSummary, WorkCompletion, WorkControl,
    Workspace, WorkspaceEntry, WorkspaceError,
};

use crate::fff::{FffError, query::merge_include_paths, types::FffConstraints};

/// The constraints of one FFF request, split at the workspace root.
pub(crate) struct PathRoutes {
    /// The index constraints. One glob replaces the include paths inside the workspace.
    pub index: FffConstraints,
    /// Is `false` when each include path is outside the workspace.
    pub searches_index: bool,
    /// The include paths outside the workspace.
    pub outside: Vec<OutsideTarget>,
}

/// One include path outside the workspace: a file, a folder, or a glob below a folder.
pub(crate) struct OutsideTarget {
    /// The folder that holds the file, the folder itself, or the folder above the glob.
    pub root: Workspace,
    /// The lexical absolute path of `root`, without a trailing `/`.
    pub label: String,
    /// The path below `root`: a file name, a glob, or `.` for the complete folder.
    pub selection: String,
    /// Is `true` when the include path names one file.
    pub file: bool,
}

/// Splits the include paths of `constraints` at the workspace root.
///
/// The relative paths and the absolute paths below the canonical or the configured root become
/// one include glob with [`merge_include_paths`]. An include path that names the root removes the
/// include constraint. An absolute path outside the root must be an existing file or folder, or a
/// glob below an existing folder. An exclude path outside the root returns [`FffError::Query`].
pub(crate) fn route_constraints(
    workspace: &Workspace,
    constraints: &FffConstraints,
) -> Result<PathRoutes, FffError> {
    let mut index = FffConstraints {
        include: Vec::with_capacity(constraints.include.len()),
        exclude: Vec::with_capacity(constraints.exclude.len()),
        git_status: constraints.git_status.clone(),
    };
    let mut outside = Vec::new();
    let mut searches_index = constraints.include.is_empty();
    for value in &constraints.include {
        match route_path(workspace, value)? {
            Route::Index(token) => {
                searches_index = true;
                index.include.push(token.unwrap_or_else(|| ".".to_owned()));
            }
            Route::Outside(path) => outside.push(resolve_target(&path)?),
        }
    }
    for value in &constraints.exclude {
        match route_path(workspace, value)? {
            Route::Index(token) => index.exclude.extend(token),
            Route::Outside(_) => {
                return Err(FffError::Query(format!(
                    "The exclude path {value} is outside the workspace root. Give an exclude path \
                     inside the workspace root."
                )));
            }
        }
    }

    index.include = merge_include_paths(&index.include)?;

    Ok(PathRoutes {
        index,
        searches_index,
        outside,
    })
}

/// Sends the files of each target in path order, each file once, with its absolute path label.
///
/// A folder or a glob skips hidden and ignored files. A file target is always sent.
pub(crate) fn walk_targets(
    targets: &[OutsideTarget],
    visit: &mut dyn FnMut(WorkspaceEntry) -> ControlFlow<()>,
    control: &WorkControl,
) -> Result<ControlFlow<(), ScanSummary>, WorkspaceError> {
    let mut seen = HashSet::new();
    let mut summary = ScanSummary {
        scanned_entries: 0,
        skipped_entries: 0,
        completion: WorkCompletion::Complete,
    };
    for target in targets {
        let scan = ScanRequest {
            selections: vec![target.selection.clone()],
            include_hidden: target.file,
            respect_gitignore: !target.file,
            exclude_directories: Vec::new(),
            file_kind: ScanFileKind::Files,
            metadata: MetadataLevel::Minimal,
            order: ScanOrder::Path,
            max_files: usize::MAX,
        };
        let walked = target.root.scan_each(&scan, control, |entry| {
            let relative = format!("{}/{}", target.label, entry.relative);
            match seen.insert(relative.clone()) {
                true => visit(WorkspaceEntry { relative, ..entry }),
                false => ControlFlow::Continue(()),
            }
        })?;
        let ControlFlow::Continue(walked) = walked else {
            return Ok(ControlFlow::Break(()));
        };
        summary.scanned_entries += walked.scanned_entries;
        summary.skipped_entries += walked.skipped_entries;
        summary.completion = walked.completion;
        if walked.completion != WorkCompletion::Complete {
            break;
        }
    }

    Ok(ControlFlow::Continue(summary))
}

enum Route {
    Index(Option<String>),
    Outside(String),
}

fn route_path(workspace: &Workspace, value: &str) -> Result<Route, FffError> {
    if !value.starts_with(['/', '\\']) && !Path::new(value).is_absolute() {
        return Ok(Route::Index(Some(value.to_owned())));
    }
    let identity = workspace.normalize_directory_path(value)?;
    if Path::new(&identity).is_absolute() {
        return Ok(Route::Outside(identity));
    }
    if identity == "." {
        return Ok(Route::Index(None));
    }

    let directory = !has_wildcards(&identity)
        && (value.ends_with(['/', '\\']) || workspace.root().join(&identity).is_dir());
    Ok(Route::Index(Some(if directory {
        format!("{identity}/")
    } else {
        identity
    })))
}

fn resolve_target(path: &str) -> Result<OutsideTarget, FffError> {
    let wildcard = path.find(['*', '?', '[', '{']);
    let file = wildcard.is_none() && fs::metadata(path).is_ok_and(|metadata| !metadata.is_dir());
    let split = match wildcard {
        Some(position) => path[..position].rfind('/'),
        None if file => path.rfind('/'),
        None => None,
    };
    let (base, selection) = split.map_or((path, "."), |position| {
        (&path[..position], &path[position + 1..])
    });
    let root = Workspace::new(if base.is_empty() { "/" } else { base }, None).map_err(|_| {
        FffError::Path(format!(
            "The include path {path} does not exist. Give an existing file or folder, or a glob \
             below an existing folder."
        ))
    })?;

    Ok(OutsideTarget {
        root,
        label: base.trim_end_matches('/').to_owned(),
        selection: selection.to_owned(),
        file,
    })
}
