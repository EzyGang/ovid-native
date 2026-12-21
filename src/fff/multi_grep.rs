use std::time::Instant;

use fff_search::GrepMode;

use crate::fff::{
    FffError,
    engine::FffEngineState,
    grep::build_grep_options,
    grep_outside::append_outside_matches,
    grep_result::{build_empty_page, is_time_budget_reached, map_grep_result},
    query::{build_query, validate_request_limits},
    route::route_constraints,
    types::{
        FffConstraints, FffGrepRequest, FffMultiGrepRequest, NativeFffCancellation,
        NativeFffGrepResult,
    },
};

/// Searches the index for paths inside the workspace and reads include paths outside it directly.
///
/// An outside file matches each pattern as literal text, with the case rule of `smart_case`.
pub(crate) fn grep_multiple(
    engine: &FffEngineState,
    request: FffMultiGrepRequest,
    cancellation: NativeFffCancellation,
) -> Result<NativeFffGrepResult, FffError> {
    engine.ensure_started()?;
    validate_patterns(engine, &request)?;

    let routes = route_constraints(&engine.workspace, &request.constraints)?;
    let started = Instant::now();
    let page = match routes.searches_index {
        true => search_index(engine, &routes.index, &request, &cancellation)?,
        false => build_empty_page("plain"),
    };
    if routes.outside.is_empty() {
        return Ok(page);
    }

    let escaped: Vec<String> = request
        .patterns
        .iter()
        .map(|text| regex::escape(text))
        .collect();
    let outside_request = FffGrepRequest {
        query: escaped.join("|"),
        constraints: routes.index,
        mode: "regex".to_owned(),
        smart_case: request.smart_case,
        file_offset: request.file_offset,
        limit: request.limit,
        matches_per_file: request.matches_per_file,
        context_before: request.context_before,
        context_after: request.context_after,
        max_file_bytes: request.max_file_bytes,
        timeout_seconds: request.timeout_seconds,
        classify_definitions: false,
    };
    let token = cancellation.token();
    append_outside_matches(
        page,
        &routes.outside,
        &outside_request,
        true,
        token,
        started,
    )
}

fn validate_patterns(
    engine: &FffEngineState,
    request: &FffMultiGrepRequest,
) -> Result<(), FffError> {
    let total_characters = request.patterns.iter().map(String::len).sum();
    validate_request_limits(
        engine,
        total_characters,
        request.limit,
        request.matches_per_file,
        request.context_before,
        request.context_after,
        request.timeout_seconds,
    )?;
    if request.patterns.is_empty() || request.patterns.iter().any(String::is_empty) {
        return Err(FffError::Query(
            "multi_grep patterns must be non-empty".to_owned(),
        ));
    }
    if request.patterns.len() > engine.limits.max_patterns {
        return Err(FffError::Limit(
            "multi_grep exceeds the pattern count limit".to_owned(),
        ));
    }
    if request
        .patterns
        .iter()
        .any(|pattern| pattern.len() > engine.limits.max_pattern_characters)
    {
        return Err(FffError::Limit(
            "multi_grep pattern exceeds the character limit".to_owned(),
        ));
    }

    Ok(())
}

fn search_index(
    engine: &FffEngineState,
    constraints: &FffConstraints,
    request: &FffMultiGrepRequest,
    cancellation: &NativeFffCancellation,
) -> Result<NativeFffGrepResult, FffError> {
    let parsed = build_query(constraints, "")?;
    let options = build_grep_options(
        engine,
        request.smart_case,
        request.file_offset,
        request.limit,
        request.matches_per_file,
        request.context_before,
        request.context_after,
        request.max_file_bytes,
        request.timeout_seconds,
        request.classify_definitions,
        GrepMode::PlainText,
        cancellation.signal(),
    )?;
    let patterns: Vec<&str> = request.patterns.iter().map(String::as_str).collect();
    engine.run_with_current_picker(|picker| {
        let started = Instant::now();
        let result = picker.multi_grep(&patterns, &parsed.constraints, &options);

        map_grep_result(
            picker,
            result,
            "plain",
            None,
            false,
            true,
            is_time_budget_reached(started, request.timeout_seconds),
        )
    })
}
