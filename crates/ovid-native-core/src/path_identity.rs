use std::borrow::Cow;
use std::path::{Component, Path, PathBuf};

use crate::{Workspace, WorkspaceError};

impl Workspace {
    /// Returns the identity of a file path for reads, writes and the observation ledger.
    ///
    /// A relative path and an absolute path below a root form become workspace-relative paths
    /// with [`normalize_relative`]. Another absolute path becomes its lexically normalized
    /// absolute form with `/` separators. Symbolic links stay unresolved, so `/tmp/x` and
    /// `/private/tmp/x` are two identities. Returns [`WorkspaceError::Path`] for a relative path
    /// that leaves the root.
    pub fn normalize_path(&self, value: &str) -> Result<String, WorkspaceError> {
        self.normalize_identity(value, normalize_relative)
    }

    /// Returns the identity of a directory path with the rules of [`Workspace::normalize_path`].
    ///
    /// The root itself becomes `.`.
    pub fn normalize_directory_path(&self, value: &str) -> Result<String, WorkspaceError> {
        self.normalize_identity(value, normalize_relative_directory)
    }

    /// Normalizes a file path below the root with [`normalize_relative`] after
    /// [`Workspace::strip_root`].
    ///
    /// Returns [`WorkspaceError::Path`] for each path outside the root.
    pub fn normalize_contained_path(&self, value: &str) -> Result<String, WorkspaceError> {
        normalize_relative(&self.strip_root(value)?)
    }

    /// Makes an absolute `value` below the canonical root or the configured root relative.
    ///
    /// The root itself becomes `.`. A relative `value` stays unchanged. Returns
    /// [`WorkspaceError::Path`] for an absolute `value` outside both root forms.
    pub fn strip_root<'a>(&self, value: &'a str) -> Result<Cow<'a, str>, WorkspaceError> {
        if !is_absolute_input(value) {
            return Ok(Cow::Borrowed(value));
        }

        let separators = value.replace('\\', "/");
        self.strip_root_prefix(Path::new(&separators))
            .map(Cow::Owned)
            .ok_or_else(|| {
                WorkspaceError::Path(format!(
                    "path is outside the workspace root {}: {value}",
                    self.configured_root().display()
                ))
            })
    }

    fn normalize_identity(
        &self,
        value: &str,
        normalize_contained: fn(&str) -> Result<String, WorkspaceError>,
    ) -> Result<String, WorkspaceError> {
        if !is_absolute_input(value) {
            return normalize_contained(value);
        }
        if value.contains('\0') {
            return Err(WorkspaceError::Path(
                "paths must contain no NUL bytes".to_owned(),
            ));
        }

        let absolute = std::path::absolute(value.replace('\\', "/"))
            .map_err(|error| WorkspaceError::Path(format!("cannot resolve {value}: {error}")))?;
        let mut normalized = PathBuf::new();
        for component in absolute.components() {
            match component {
                Component::ParentDir => {
                    normalized.pop();
                }
                Component::CurDir => (),
                other => normalized.push(other),
            }
        }
        if let Some(relative) = self.strip_root_prefix(&normalized) {
            return normalize_contained(&relative);
        }

        let text = normalized
            .to_str()
            .ok_or_else(|| WorkspaceError::Path(format!("path is not valid UTF-8: {value}")))?;
        Ok(text.replace('\\', "/"))
    }

    fn strip_root_prefix(&self, path: &Path) -> Option<String> {
        let canonical = self.root().to_string_lossy();
        // Windows canonicalization gives a `\\?\C:\` root, which never prefixes a `C:\` path.
        let drive_root = canonical
            .strip_prefix(r"\\?\")
            .filter(|rest| !rest.starts_with(r"UNC\"))
            .map(Path::new);
        let roots = [Some(self.root()), drive_root, Some(self.configured_root())];
        roots.into_iter().flatten().find_map(|root| {
            let relative = path.strip_prefix(root).ok()?.to_string_lossy();
            Some(if relative.is_empty() {
                ".".to_owned()
            } else {
                relative.into_owned()
            })
        })
    }
}

/// Normalizes a relative file path to `/` separators, or returns [`WorkspaceError::Path`].
pub fn normalize_relative(value: &str) -> Result<String, WorkspaceError> {
    let normalized = split_normalized_components(value)?;
    if normalized.is_empty() {
        return Err(WorkspaceError::Path(format!(
            "workspace paths must identify a file: {value}"
        )));
    }

    Ok(normalized.join("/"))
}

/// Normalizes a relative directory path with `.` as the root, or returns [`WorkspaceError::Path`].
pub fn normalize_relative_directory(value: &str) -> Result<String, WorkspaceError> {
    let normalized = split_normalized_components(value)?;
    Ok(if normalized.is_empty() {
        ".".to_owned()
    } else {
        normalized.join("/")
    })
}

pub(crate) fn validate_relative(value: &str) -> Result<(), WorkspaceError> {
    let separators = value.replace('\\', "/");
    if separators.is_empty() || separators.contains('\0') {
        return Err(WorkspaceError::Path(
            "workspace paths must be non-empty and contain no NUL bytes".to_owned(),
        ));
    }

    let path = Path::new(&separators);
    let bytes = separators.as_bytes();
    let windows_prefix = bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':';
    if path.is_absolute()
        || windows_prefix
        || separators.starts_with("//")
        || path
            .components()
            .any(|component| matches!(component, Component::Prefix(_) | Component::ParentDir))
    {
        return Err(WorkspaceError::Path(format!(
            "workspace path must remain relative: {value}"
        )));
    }

    Ok(())
}

fn is_absolute_input(value: &str) -> bool {
    value.starts_with(['/', '\\']) || Path::new(value).is_absolute()
}

fn split_normalized_components(value: &str) -> Result<Vec<String>, WorkspaceError> {
    let separators = value.replace('\\', "/");
    validate_relative(&separators)?;
    let mut normalized = Vec::new();
    for component in Path::new(&separators).components() {
        match component {
            Component::CurDir => (),
            Component::Normal(component) => normalized.push(
                component
                    .to_str()
                    .ok_or_else(|| {
                        WorkspaceError::Path(format!("workspace path is not valid UTF-8: {value}"))
                    })?
                    .to_owned(),
            ),
            Component::Prefix(_) | Component::RootDir | Component::ParentDir => {
                return Err(WorkspaceError::Path(format!(
                    "workspace path must remain relative: {value}"
                )));
            }
        }
    }
    Ok(normalized)
}
