use std::{
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::Instant,
};

use fff_search::{FFFQuery, GrepMode, GrepSearchOptions};

use crate::fff::{
    FffError,
    engine::FffEngineState,
    grep_outside::append_outside_matches,
    grep_result::{build_empty_page, is_time_budget_reached, map_grep_result},
    query::{build_pattern_error, build_query, resolve_mode, validate_request_limits},
    route::route_constraints,
    types::{FffGrepRequest, NativeFffCancellation, NativeFffGrepResult},
};

/// Searches the index for paths inside the workspace and reads include paths outside it directly.
pub(crate) fn grep(
    engine: &FffEngineState,
    request: FffGrepRequest,
    cancellation: NativeFffCancellation,
) -> Result<NativeFffGrepResult, FffError> {
    engine.ensure_started()?;
    validate_request_limits(
        engine,
        request.query.len(),
        request.limit,
        request.matches_per_file,
        request.context_before,
        request.context_after,
        request.timeout_seconds,
    )?;
    if request.query.is_empty() {
        return Err(FffError::Query("grep query must not be empty".to_owned()));
    }

    search_routes(engine, &request, &cancellation)
}

fn search_routes(
    engine: &FffEngineState,
    request: &FffGrepRequest,
    cancellation: &NativeFffCancellation,
) -> Result<NativeFffGrepResult, FffError> {
    let routes = route_constraints(&engine.workspace, &request.constraints)?;
    // Without a match, FFF searches its complete index for the raw query, outside each constraint.
    let query = FFFQuery {
        raw_query: "",
        ..build_query(&routes.index, &request.query)?
    };
    let mode = resolve_mode(&request.mode, &request.query)?;
    let started = Instant::now();
    let signal = cancellation.signal();
    let regex = mode == GrepMode::Regex;
    let page = match routes.searches_index {
        true => execute_grep(engine, &query, request, mode, signal.clone(), None)?,
        false => build_empty_page(if regex { "regex" } else { "plain" }),
    };
    let token = cancellation.token();
    let result = append_outside_matches(page, &routes.outside, request, regex, token, started)?;
    if routes.searches_index
        && request.mode == "auto"
        && result.0.is_empty()
        && result.9.is_none()
        && mode != GrepMode::Fuzzy
    {
        let fallback_from = Some(get_mode_name(mode));
        return execute_grep(
            engine,
            &query,
            request,
            GrepMode::Fuzzy,
            signal,
            fallback_from,
        );
    }

    Ok(result)
}

fn execute_grep(
    engine: &FffEngineState,
    query: &FFFQuery<'_>,
    request: &FffGrepRequest,
    mode: GrepMode,
    cancellation: Arc<AtomicBool>,
    fallback_from: Option<&str>,
) -> Result<NativeFffGrepResult, FffError> {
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
        mode,
        cancellation,
    )?;
    engine.run_with_current_picker(|picker| {
        let started = Instant::now();
        let result = picker.grep(query, &options);
        if let Some(error) = result.regex_fallback_error.as_ref() {
            return Err(build_pattern_error(error));
        }

        map_grep_result(
            picker,
            result,
            get_mode_name(mode),
            fallback_from,
            mode == GrepMode::Fuzzy,
            true,
            is_time_budget_reached(started, request.timeout_seconds),
        )
    })
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn build_grep_options(
    engine: &FffEngineState,
    smart_case: bool,
    file_offset: usize,
    limit: usize,
    matches_per_file: usize,
    context_before: usize,
    context_after: usize,
    max_file_bytes: u64,
    timeout_seconds: f64,
    classify_definitions: bool,
    mode: GrepMode,
    cancellation: Arc<AtomicBool>,
) -> Result<GrepSearchOptions, FffError> {
    if max_file_bytes > engine.limits.max_file_bytes {
        return Err(FffError::Limit(
            "grep exceeds the maximum file byte limit".to_owned(),
        ));
    }

    Ok(GrepSearchOptions {
        max_file_size: max_file_bytes,
        max_matches_per_file: matches_per_file,
        smart_case,
        casing: None,
        file_offset,
        page_limit: limit,
        mode,
        time_budget_ms: (timeout_seconds * 1_000.0) as u64,
        enforce_time_budget: false,
        before_context: context_before,
        after_context: context_after,
        classify_definitions,
        trim_whitespace: false,
        abort_signal: Some(cancellation),
    })
}

fn get_mode_name(mode: GrepMode) -> &'static str {
    match mode {
        GrepMode::PlainText => "plain",
        GrepMode::Regex => "regex",
        GrepMode::Fuzzy => "fuzzy",
    }
}

pub(crate) fn check_cancelled(signal: &AtomicBool) -> Result<(), FffError> {
    if signal.load(Ordering::Acquire) {
        return Err(FffError::Cancelled);
    }

    Ok(())
}
