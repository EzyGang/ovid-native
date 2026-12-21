use fff_search::{Constraint, FFFQuery, FuzzyQuery, GitStatusFilter, GrepMode};

use crate::fff::{FffError, engine::FffEngineState, types::FffConstraints};

pub(crate) fn build_query<'a>(
    constraints: &'a FffConstraints,
    query: &'a str,
) -> Result<FFFQuery<'a>, FffError> {
    let mut parsed = Vec::with_capacity(constraints.include.len() + constraints.exclude.len() + 1);
    for value in &constraints.include {
        parsed.push(parse_path_constraint(value)?);
    }
    for value in &constraints.exclude {
        parsed.push(Constraint::Not(Box::new(parse_path_constraint(value)?)));
    }
    if let Some(status) = constraints.git_status.as_deref() {
        let status = match status {
            "clean" => GitStatusFilter::Unmodified,
            "modified" => GitStatusFilter::Modified,
            "staged" => GitStatusFilter::Staged,
            "untracked" => GitStatusFilter::Untracked,
            _ => {
                return Err(FffError::Query(
                    "unknown FFF Git status constraint".to_owned(),
                ));
            }
        };
        parsed.push(Constraint::GitStatus(status));
    }

    Ok(FFFQuery {
        raw_query: query,
        constraints: parsed,
        fuzzy_query: if query.is_empty() {
            FuzzyQuery::Empty
        } else {
            FuzzyQuery::Text(query)
        },
        location: None,
    })
}

/// The `auto` mode searches a valid regular expression as a regex and other text as plain text.
pub(crate) fn resolve_mode(mode: &str, query: &str) -> Result<GrepMode, FffError> {
    match mode {
        "plain" => Ok(GrepMode::PlainText),
        "fuzzy" => Ok(GrepMode::Fuzzy),
        "regex" => regex::Regex::new(query)
            .map(|_| GrepMode::Regex)
            .map_err(|error| build_pattern_error(&error.to_string())),
        "auto"
            if fff_search::has_regex_metacharacters(query) && regex::Regex::new(query).is_ok() =>
        {
            Ok(GrepMode::Regex)
        }
        "auto" => Ok(GrepMode::PlainText),
        _ => Err(FffError::Configuration("unknown FFF grep mode".to_owned())),
    }
}

/// Builds the error for an invalid regular expression from the `message` of the regex engine.
///
/// The error keeps only the last line of `message`, so it does not repeat the query.
pub(crate) fn build_pattern_error(message: &str) -> FffError {
    let reason = message.lines().last().unwrap_or_default();
    FffError::Pattern(format!(
        "The query is not a valid regular expression ({}). Send mode \"plain\" to search for the \
         literal text, or escape the special characters with a backslash.",
        reason.trim_start_matches("error: ")
    ))
}

fn parse_path_constraint(value: &str) -> Result<Constraint<'_>, FffError> {
    validate_constraint(value)?;
    if value.ends_with('/') {
        return Ok(Constraint::PathSegment(value.trim_end_matches('/')));
    }
    if fff_search::glob_detect::has_wildcards(value) {
        globset::Glob::new(value).map_err(|error| FffError::Query(error.to_string()))?;
        return Ok(Constraint::Glob(value));
    }

    Ok(Constraint::FilePath(value))
}

fn validate_constraint(value: &str) -> Result<(), FffError> {
    let has_parent = value.split(['/', '\\']).any(|component| component == "..");
    let has_drive_prefix = value.as_bytes().get(1) == Some(&b':');
    if value.is_empty()
        || value.starts_with(['/', '\\', '!'])
        || has_drive_prefix
        || has_parent
        || value
            .chars()
            .any(|character| character.is_ascii_whitespace() || character == '\0')
    {
        return Err(FffError::Query(format!(
            "The path {value:?} is not a valid constraint. Give a path or glob relative to the \
             workspace root, without \"..\", whitespace or a leading \"!\"."
        )));
    }

    Ok(())
}

pub(crate) fn validate_request_limits(
    engine: &FffEngineState,
    query_characters: usize,
    limit: usize,
    matches_per_file: usize,
    context_before: usize,
    context_after: usize,
    timeout_seconds: f64,
) -> Result<(), FffError> {
    let limits = &engine.limits;
    let checks = [
        (
            "query characters",
            query_characters,
            limits.max_query_characters,
        ),
        ("limit", limit, limits.max_results),
        (
            "matches_per_file",
            matches_per_file,
            limits.max_matches_per_file,
        ),
        (
            "limit + matches_per_file - 1",
            limit.saturating_add(matches_per_file).saturating_sub(1),
            limits.max_results,
        ),
        ("context_before", context_before, limits.max_context_lines),
        ("context_after", context_after, limits.max_context_lines),
    ];
    let mut exceeded: Vec<String> = checks
        .iter()
        .filter(|(_, value, maximum)| value > maximum)
        .map(|(name, value, maximum)| format!("{name} {value} > {maximum}"))
        .collect();
    if timeout_seconds > 0.0 && timeout_seconds > limits.max_search_timeout_seconds {
        exceeded.push(format!(
            "timeout_seconds {timeout_seconds} > {}",
            limits.max_search_timeout_seconds
        ));
    }
    if !exceeded.is_empty() {
        return Err(FffError::Limit(format!(
            "FFF request exceeds configured limits: {}",
            exceeded.join(", ")
        )));
    }

    Ok(())
}
