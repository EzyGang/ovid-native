use std::path::Path;

use ovid_native_core::Cancellation;

use crate::ast::AstError;
use crate::ast::types::{ApplyResult, RewriteComputation};
use crate::workspace::{WorkspaceError, preflight_write, replace_file};

pub(crate) fn apply(
    root: &Path,
    computation: &RewriteComputation,
    cancellation: &Cancellation,
) -> Result<ApplyResult, AstError> {
    if computation.root != root {
        return Err(AstError::Configuration(
            "rewrite proposal belongs to a different workspace".to_owned(),
        ));
    }
    let mut stale = Vec::new();
    for file in &computation.files {
        if cancellation.is_cancelled() {
            return Err(AstError::Cancelled);
        }
        match preflight_write(root, &file.path, &file.original_sha256) {
            Ok(()) => (),
            Err(WorkspaceError::Stale(_)) => stale.push(file.path.clone()),
            Err(error) => return Err(error.into()),
        }
    }
    if !stale.is_empty() {
        return Err(AstError::Stale(format!(
            "rewrite proposal is stale for: {}",
            stale.join(", ")
        )));
    }
    if cancellation.is_cancelled() {
        return Err(AstError::Cancelled);
    }

    let mut applied = Vec::new();
    for file in &computation.files {
        if cancellation.is_cancelled() {
            return Err(AstError::Cancelled);
        }
        let result = replace_file(
            root,
            &file.path,
            &file.original_sha256,
            file.updated.as_bytes(),
            cancellation,
        );
        match result {
            Ok(()) => (),
            Err(WorkspaceError::Stale(message)) if applied.is_empty() => {
                return Err(AstError::Stale(message));
            }
            Err(error) => {
                let applied_paths = if applied.is_empty() {
                    "none".to_owned()
                } else {
                    applied.join(", ")
                };
                return Err(AstError::Write(format!(
                    "failed to replace {} after writing {applied_paths}: {error:?}",
                    file.path
                )));
            }
        }
        applied.push(file.path.clone());
    }

    Ok(ApplyResult {
        files: computation.list_changes(),
        total_replacements: computation.total_replacements,
    })
}
