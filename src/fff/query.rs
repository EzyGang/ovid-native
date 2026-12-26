use fff_search::{Constraint, FFFQuery, FuzzyQuery, GitStatusFilter, GrepMode};

use crate::fff::{FffError, engine::FffEngineState, types::FffConstraints};

/// Builds the FFF query for `constraints`, whose include paths come from [`merge_include_paths`].
pub(crate) fn build_query<'a>(
    constraints: &'a FffConstraints,
    query: &'a str,
) -> Result<FFFQuery<'a>, FffError> {
    let mut parsed = Vec::with_capacity(constraints.include.len() + constraints.exclude.len() + 1);
    parsed.extend(
        constraints
            .include
            .iter()
            .map(|glob| Constraint::Glob(glob)),
    );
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

/// Merges include paths into one glob that matches each path from the root and all files below it.
///
/// FFF requires a file to match every constraint, so the paths become the alternatives of one
/// glob. Returns no glob when a path names the root. A `\` separates folders, as in the other file
/// tools.
pub(crate) fn merge_include_paths(paths: &[String]) -> Result<Vec<String>, FffError> {
    let mut globs = Vec::with_capacity(paths.len() * 2);
    for path in paths {
        validate_constraint(path)?;
        let separators = path.replace('\\', "/");
        let parts: Vec<&str> = separators
            .split('/')
            .filter(|part| !matches!(*part, "" | "."))
            .collect();
        if parts.is_empty() {
            return Ok(Vec::new());
        }

        let relative = parts.join("/");
        let literal = !fff_search::glob_detect::has_wildcards(&relative);
        let glob = if literal {
            globset::escape(&relative).replace(',', "[,]")
        } else {
            globset::Glob::new(&relative).map_err(|error| FffError::Query(error.to_string()))?;
            escape_separating_commas(&relative)
        };
        let folder = separators.ends_with('/');
        if literal || folder {
            globs.push(format!("{glob}/**"));
        }
        if !folder {
            globs.push(glob);
        }
    }
    if globs.is_empty() {
        return Ok(globs);
    }

    Ok(vec![format!("{{{}}}", globs.join(","))])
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

/// Keeps a comma outside braces literal when `glob` becomes one alternative of a larger glob.
fn escape_separating_commas(glob: &str) -> String {
    let mut escaped = String::with_capacity(glob.len());
    let mut characters = glob.chars().peekable();
    let mut depth = 0_usize;
    while let Some(character) = characters.next() {
        match character {
            ',' if depth == 0 => {
                escaped.push_str("[,]");
                continue;
            }
            '{' => depth += 1,
            '}' => depth = depth.saturating_sub(1),
            _ => (),
        }
        escaped.push(character);
        if character == '[' {
            escaped.extend(characters.next_if(|next| matches!(next, '!' | '^')));
            // A `]` in the first position is a member of the class and does not close it.
            escaped.extend(characters.next());
            while let Some(member) = characters.next_if(|next| *next != ']') {
                escaped.push(member);
            }
        }
    }
    escaped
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
