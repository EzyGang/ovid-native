use std::collections::HashMap;
use std::collections::hash_map::Entry;

use crate::ast::{
    AstError,
    matches::build_match,
    source::{Selection, compile_pattern, select},
    types::{Issue, SearchRequest, SearchResult},
};
use crate::line_index::LineIndex;

pub(crate) fn search(
    root: &std::path::Path,
    request: &SearchRequest,
) -> Result<SearchResult, AstError> {
    if request.pattern.is_empty() || request.pattern.contains('\0') {
        return Err(AstError::Pattern(
            "AST patterns must be non-empty and contain no NUL bytes".to_owned(),
        ));
    }
    if request.limit == 0 {
        return Err(AstError::Configuration(
            "search limit must be positive".to_owned(),
        ));
    }
    let Selection {
        files,
        unsupported_files,
        strictness,
        mut reader,
    } = select(root, &request.scope)?;
    let mut patterns = HashMap::new();
    for (_, language) in &files {
        if let Entry::Vacant(entry) = patterns.entry(*language) {
            entry.insert(compile_pattern(&request.pattern, *language, &strictness)?);
        }
    }

    let mut matches = Vec::new();
    let mut total_matches = 0;
    let mut files_with_matches = 0;
    let mut limit_reached = false;

    for (candidate, language) in files {
        let Some(tree) = reader.read(&candidate, language)? else {
            continue;
        };
        let source = tree.source();
        let before_file = total_matches;
        let pattern = &patterns[&language];
        let mut lines = None;
        for matched in tree.root().find_all(pattern) {
            if request.scope.cancellation.is_cancelled() {
                return Err(AstError::Cancelled);
            }
            if total_matches == request.scope.limits.max_matches {
                limit_reached = true;
                reader.issues.push(Issue {
                    path: None,
                    language: None,
                    kind: "limit_reached",
                    message: format!("search stopped at the {total_matches} match limit"),
                });
                break;
            }
            if total_matches >= request.offset && matches.len() < request.limit {
                matches.push(build_match(
                    &candidate,
                    language,
                    source,
                    lines.get_or_insert_with(|| LineIndex::new(source)),
                    &matched,
                    request.include_captures,
                ));
            }
            total_matches += 1;
        }
        if total_matches > before_file {
            files_with_matches += 1;
        }
        if limit_reached {
            break;
        }
    }
    let truncated = limit_reached || total_matches.saturating_sub(request.offset) > matches.len();
    Ok(SearchResult {
        matches,
        total_matches,
        files_searched: reader.files_searched,
        files_with_matches,
        unsupported_files,
        truncated,
        issues: reader.issues,
    })
}
