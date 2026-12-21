use fff_search::{
    FFFMode, FFFQuery, FilePicker, FilePickerOptions, FuzzySearchOptions, GitRecencyConfig,
    MixedItemRef, PaginationArgs, Score,
};

use crate::fff::FffError;
use crate::fff::engine::FffEngineState;
use crate::fff::query::{build_query, validate_request_limits};
use crate::fff::route::{OutsideTarget, route_constraints};
use crate::fff::types::{FffConstraints, FffFindRequest, NativeFffFindResult, NativeFffPathMatch};

/// Finds paths in the index and in the include folders outside the workspace.
///
/// The index matches come first. Each outside target follows in include order with absolute
/// paths. One `offset` pages the joined list.
pub(crate) fn find(
    engine: &FffEngineState,
    request: FffFindRequest,
) -> Result<NativeFffFindResult, FffError> {
    engine.ensure_started()?;
    validate_request_limits(engine, request.query.len(), request.limit, 1, 0, 0, 0.0)?;
    if !request.query.chars().any(char::is_alphanumeric)
        && request.constraints.include.is_empty()
        && request.constraints.exclude.is_empty()
        && request.constraints.git_status.is_none()
    {
        return Err(FffError::Query(
            "find query must contain an alphanumeric character or typed constraints".to_owned(),
        ));
    }

    let routes = route_constraints(&engine.workspace, &request.constraints)?;
    let mut page = FindPage {
        offset: request.offset,
        limit: request.limit,
        matches: Vec::new(),
        total: 0,
    };
    if routes.searches_index {
        let query = build_query(&routes.index, &request.query)?;
        engine.run_with_current_picker(|picker| page.add(picker, &query, &request.kind, None))?;
    }
    for target in &routes.outside {
        find_outside(target, &request, &mut page)?;
    }
    let shown = request.offset + page.matches.len();

    Ok((
        page.matches,
        page.total,
        (shown < page.total).then_some(shown),
        true,
    ))
}

struct FindPage {
    offset: usize,
    limit: usize,
    matches: Vec<NativeFffPathMatch>,
    total: usize,
}

impl FindPage {
    fn add(
        &mut self,
        picker: &FilePicker,
        query: &FFFQuery<'_>,
        kind: &str,
        label: Option<&str>,
    ) -> Result<(), FffError> {
        let options = FuzzySearchOptions {
            pagination: PaginationArgs {
                offset: if self.limit == 0 {
                    usize::MAX
                } else {
                    self.offset
                },
                limit: self.limit.max(1),
            },
            ..Default::default()
        };
        let (mut matches, total) = search_picker(picker, query, kind, options)?;
        if let Some(label) = label {
            for matched in &mut matches {
                matched.0 = format!("{label}/{}", matched.0.trim_start_matches('/'));
            }
        }
        self.total += total;
        self.offset = self.offset.saturating_sub(total);
        self.limit = self.limit.saturating_sub(matches.len());
        self.matches.extend(matches);
        Ok(())
    }
}

fn search_picker(
    picker: &FilePicker,
    query: &FFFQuery<'_>,
    kind: &str,
    options: FuzzySearchOptions<'_>,
) -> Result<(Vec<NativeFffPathMatch>, usize), FffError> {
    match kind {
        "file" => {
            let result = picker.fuzzy_search(query, None, options);
            let values =
                collect_path_matches(picker, result.items, result.scores, build_file_match);
            Ok((values, result.total_matched))
        }
        "directory" => {
            let result = picker.fuzzy_search_directories(query, options);
            let values =
                collect_path_matches(picker, result.items, result.scores, build_directory_match);
            Ok((values, result.total_matched))
        }
        "any" => {
            let result = picker.fuzzy_search_mixed(query, None, options);
            let values =
                collect_path_matches(picker, result.items, result.scores, build_mixed_match);
            Ok((values, result.total_matched))
        }
        _ => Err(FffError::Configuration("unknown FFF find kind".to_owned())),
    }
}

fn find_outside(
    target: &OutsideTarget,
    request: &FffFindRequest,
    page: &mut FindPage,
) -> Result<(), FffError> {
    let options = FilePickerOptions {
        base_path: target.root.root().to_string_lossy().into_owned(),
        mode: FFFMode::Ai,
        watch: false,
        git_recency: GitRecencyConfig {
            enabled: false,
            ..GitRecencyConfig::default()
        },
        ..FilePickerOptions::default()
    };
    let mut picker = FilePicker::new(options).map_err(|error| match error {
        fff_search::Error::FilesystemRoot(_) => FffError::Path(format!(
            "find_files does not search the file system root or the home folder ({}). Give a \
             folder below it.",
            target.label
        )),
        other => FffError::Runtime(other.to_string()),
    })?;
    picker
        .collect_files()
        .map_err(|error| FffError::Runtime(error.to_string()))?;
    let constraints = FffConstraints {
        include: (target.selection != ".")
            .then(|| target.selection.clone())
            .into_iter()
            .collect(),
        exclude: Vec::new(),
        git_status: None,
    };
    let query = build_query(&constraints, &request.query)?;
    page.add(&picker, &query, &request.kind, Some(&target.label))
}

fn collect_path_matches<I, F>(
    picker: &fff_search::FilePicker,
    items: Vec<I>,
    scores: Vec<Score>,
    path_match: F,
) -> Vec<NativeFffPathMatch>
where
    F: Fn(&fff_search::FilePicker, I, bool) -> NativeFffPathMatch,
{
    items
        .into_iter()
        .zip(scores)
        .map(|(item, score)| path_match(picker, item, score.exact_match))
        .collect()
}

fn build_file_match(
    picker: &fff_search::FilePicker,
    item: &fff_search::FileItem,
    exact_match: bool,
) -> NativeFffPathMatch {
    let status = normalize_git_status(fff_search::git::format_git_status(item.git_status));
    (
        normalize_path(item.relative_path(picker)),
        "file".to_owned(),
        exact_match,
        Some(item.size),
        Some(item.modified),
        status,
    )
}

fn build_directory_match(
    picker: &fff_search::FilePicker,
    item: &fff_search::DirItem,
    exact_match: bool,
) -> NativeFffPathMatch {
    let mut path = normalize_path(item.relative_path(picker));
    if !path.ends_with('/') {
        path.push('/');
    }

    (
        path,
        "directory".to_owned(),
        exact_match,
        None,
        None,
        "unknown".to_owned(),
    )
}

fn build_mixed_match(
    picker: &fff_search::FilePicker,
    item: MixedItemRef<'_>,
    exact_match: bool,
) -> NativeFffPathMatch {
    match item {
        MixedItemRef::File(item) => build_file_match(picker, item, exact_match),
        MixedItemRef::Dir(item) => build_directory_match(picker, item, exact_match),
    }
}

pub(crate) fn normalize_path(value: String) -> String {
    value.replace('\\', "/")
}

pub(crate) fn normalize_git_status(value: &str) -> String {
    match value {
        "staged_new" | "staged_modified" | "staged_deleted" => "staged".to_owned(),
        other => other.to_owned(),
    }
}
