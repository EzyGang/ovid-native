use std::time::{Duration, Instant};

use fff_search::{FFFQuery, FilePicker, GrepMode, GrepSearchOptions};
use ovid_native_core::Cancellation;

use crate::fff::{
    FffError,
    engine::FffEngine,
    grep_outside::append_outside_matches,
    grep_result::{build_empty_page, convert_page, get_mode_name},
    query::{build_pattern_error, build_query, resolve_mode, validate_request_limits},
    route::route_constraints,
    types::{FffGrepOptions, FffGrepRequest, FffGrepResult, FffMultiGrepRequest},
};

/// Searches the index for paths inside the workspace and reads include paths outside it directly.
pub(crate) fn grep(
    engine: &FffEngine,
    request: &FffGrepRequest,
    cancellation: &Cancellation,
) -> Result<FffGrepResult, FffError> {
    let options = &request.options;
    engine.ensure_started()?;
    validate_grep_limits(engine, request.query.len(), options)?;
    if request.query.is_empty() {
        return Err(FffError::Query("grep query must not be empty".to_owned()));
    }

    let routes = route_constraints(&engine.workspace, &options.constraints)?;
    // Without a match, FFF searches its complete index for the raw query, outside each constraint.
    let query = FFFQuery {
        raw_query: "",
        ..build_query(&routes.index, &request.query)?
    };
    let mode = resolve_mode(&request.mode, &request.query)?;
    let started = Instant::now();
    let search_with = |mode| {
        search_index(engine, options, mode, cancellation, |picker, options| {
            picker.grep(&query, options)
        })
    };
    let regex = mode == GrepMode::Regex;
    let page = if routes.searches_index {
        search_with(mode)?
    } else {
        build_empty_page(if regex { "regex" } else { "plain" })
    };
    let page = append_outside_matches(
        page,
        &routes.outside,
        (&request.query, regex),
        options,
        cancellation,
        started,
    )?;
    let has_result = !page.matches.is_empty() || page.next_file_offset.is_some();
    if !routes.searches_index || request.mode != "auto" || has_result || mode == GrepMode::Fuzzy {
        return Ok(page);
    }

    Ok(FffGrepResult {
        fallback_from: Some(get_mode_name(mode)),
        ..search_with(GrepMode::Fuzzy)?
    })
}

/// Searches the index for paths inside the workspace and reads include paths outside it directly.
///
/// An outside file matches each pattern as literal text, with the case rule of `smart_case`.
pub(crate) fn grep_multiple(
    engine: &FffEngine,
    request: &FffMultiGrepRequest,
    cancellation: &Cancellation,
) -> Result<FffGrepResult, FffError> {
    let options = &request.options;
    engine.ensure_started()?;
    validate_grep_limits(
        engine,
        request.patterns.iter().map(String::len).sum(),
        options,
    )?;
    validate_patterns(engine, &request.patterns)?;

    let routes = route_constraints(&engine.workspace, &options.constraints)?;
    let started = Instant::now();
    let page = if routes.searches_index {
        let query = build_query(&routes.index, "")?;
        let patterns: Vec<&str> = request.patterns.iter().map(String::as_str).collect();
        search_index(
            engine,
            options,
            GrepMode::PlainText,
            cancellation,
            |picker, options| picker.multi_grep(&patterns, &query.constraints, options),
        )?
    } else {
        build_empty_page("plain")
    };
    let escaped: Vec<String> = request
        .patterns
        .iter()
        .map(|text| regex::escape(text))
        .collect();
    append_outside_matches(
        page,
        &routes.outside,
        (&escaped.join("|"), true),
        options,
        cancellation,
        started,
    )
}

fn validate_grep_limits(
    engine: &FffEngine,
    query_characters: usize,
    options: &FffGrepOptions,
) -> Result<(), FffError> {
    validate_request_limits(
        engine,
        query_characters,
        options.limit,
        options.matches_per_file,
        options.context_before,
        options.context_after,
        options.timeout_seconds,
    )
}

fn validate_patterns(engine: &FffEngine, patterns: &[String]) -> Result<(), FffError> {
    if patterns.is_empty() || patterns.iter().any(String::is_empty) {
        return Err(FffError::Query(
            "multi_grep patterns must be non-empty".to_owned(),
        ));
    }
    if patterns.len() > engine.limits.max_patterns {
        return Err(FffError::Limit(
            "multi_grep exceeds the pattern count limit".to_owned(),
        ));
    }
    if patterns
        .iter()
        .any(|pattern| pattern.len() > engine.limits.max_pattern_characters)
    {
        return Err(FffError::Limit(
            "multi_grep pattern exceeds the character limit".to_owned(),
        ));
    }

    Ok(())
}

fn search_index<F>(
    engine: &FffEngine,
    options: &FffGrepOptions,
    mode: GrepMode,
    cancellation: &Cancellation,
    search: F,
) -> Result<FffGrepResult, FffError>
where
    F: for<'p> FnOnce(&'p FilePicker, &GrepSearchOptions) -> fff_search::GrepResult<'p>,
{
    if options.max_file_bytes > engine.limits.max_file_bytes {
        return Err(FffError::Limit(
            "grep exceeds the maximum file byte limit".to_owned(),
        ));
    }

    let search_options = GrepSearchOptions {
        max_file_size: options.max_file_bytes,
        max_matches_per_file: options.matches_per_file,
        smart_case: options.smart_case,
        casing: None,
        file_offset: options.file_offset,
        page_limit: options.limit,
        mode,
        time_budget_ms: (options.timeout_seconds * 1_000.0) as u64,
        enforce_time_budget: false,
        before_context: options.context_before,
        after_context: options.context_after,
        classify_definitions: options.classify_definitions,
        trim_whitespace: false,
        abort_signal: Some(cancellation.share_flag()),
    };
    engine.run_with_current_picker(|picker| {
        let started = Instant::now();
        let result = search(picker, &search_options);
        if let Some(error) = result.regex_fallback_error.as_ref() {
            return Err(build_pattern_error(error));
        }
        let time_budget_reached =
            started.elapsed() >= Duration::from_secs_f64(options.timeout_seconds);
        convert_page(picker, result, mode, time_budget_reached)
    })
}
