use std::path::Path;

use ignore::WalkBuilder;

use crate::fff::FffError;
use crate::fff::engine::FffEngineState;

/// Applies workspace path changes to the index in their order.
///
/// Each change holds a workspace-relative file path and `true` when the file no longer exists.
/// A new file joins the index only when the FFF scan rules admit it.
/// Returns `false` when the index rejects a change and needs a full rescan.
pub(crate) fn update_paths(
    engine: &FffEngineState,
    changes: Vec<(String, bool)>,
) -> Result<bool, FffError> {
    engine.ensure_open()?;
    let mut guard = engine
        .picker
        .write()
        .map_err(|error| FffError::Runtime(error.to_string()))?;
    let picker = guard
        .as_mut()
        .ok_or_else(|| FffError::Runtime("FFF picker is unavailable".to_owned()))?;
    let base = picker.base_path().to_path_buf();
    let git_repository = picker.has_git_repo();

    for (relative, removed) in changes {
        let path = base.join(&relative);
        if removed {
            picker.remove_file_by_path(&path);
            continue;
        }
        let known = picker.get_file_by_path(&path).is_some();
        if (known || is_admitted(&base, &relative, git_repository))
            && picker.handle_create_or_modify(&path).is_none()
        {
            return Ok(false);
        }
    }

    Ok(true)
}

/// Walks only the ancestors of `relative` with the walker settings of the FFF scan.
fn is_admitted(base: &Path, relative: &str, git_repository: bool) -> bool {
    let relative = Path::new(relative);
    if relative
        .components()
        .any(|component| component.as_os_str() == ".git")
    {
        return false;
    }
    let target = base.join(relative);
    let ancestors = target.clone();

    WalkBuilder::new(base)
        .hidden(!git_repository)
        .git_ignore(true)
        .git_exclude(true)
        .git_global(true)
        .ignore(true)
        .follow_links(false)
        .max_depth(Some(relative.components().count()))
        .filter_entry(move |entry| ancestors.starts_with(entry.path()))
        .build()
        .filter_map(Result::ok)
        .any(|entry| entry.path() == target && entry.file_type().is_some_and(|kind| kind.is_file()))
}
