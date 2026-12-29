use fff_search::GrepMode;

use crate::fff::{
    FffError,
    find::{normalize_git_status, normalize_path},
    types::{FffGrepMatch, FffGrepResult},
};

pub(crate) fn convert_page(
    picker: &fff_search::FilePicker,
    result: fff_search::GrepResult<'_>,
    mode: GrepMode,
    time_budget_reached: bool,
) -> Result<FffGrepResult, FffError> {
    let approximate = mode == GrepMode::Fuzzy;
    let matches = result
        .matches
        .into_iter()
        .map(|matched| {
            let file = result.files.get(matched.file_index).ok_or_else(|| {
                FffError::Runtime("FFF returned an invalid file index".to_owned())
            })?;
            let line_number = matched.line_number as usize;
            let first_before = line_number.saturating_sub(matched.context_before.len());
            Ok(FffGrepMatch {
                path: normalize_path(file.relative_path(picker)),
                line_number,
                column: matched.col + 1,
                byte_offset: matched.byte_offset,
                line_text: matched.line_content,
                ranges: matched
                    .match_byte_offsets
                    .iter()
                    .map(|(start, end)| (*start as usize, *end as usize))
                    .collect(),
                context_before: (first_before..).zip(matched.context_before).collect(),
                context_after: (line_number + 1..).zip(matched.context_after).collect(),
                approximate: approximate || matched.fuzzy_score.is_some(),
                is_definition: matched.is_definition,
                git_status: normalize_git_status(fff_search::git::format_git_status(
                    file.git_status,
                )),
            })
        })
        .collect::<Result<Vec<_>, FffError>>()?;
    let next_file_offset = (result.next_file_offset != 0).then_some(result.next_file_offset);

    Ok(FffGrepResult {
        matches,
        mode: get_mode_name(mode),
        fallback_from: None,
        approximate,
        completion: match next_file_offset {
            None => "complete",
            Some(_) if time_budget_reached => "time_budget_reached",
            Some(_) => "page_limit_reached",
        },
        total_files: result.total_files,
        filtered_files: result.filtered_file_count,
        files_searched: result.total_files_searched,
        files_with_matches: result.files_with_matches,
        next_file_offset,
        index_complete: true,
    })
}

pub(crate) fn build_empty_page(mode: &'static str) -> FffGrepResult {
    FffGrepResult {
        matches: Vec::new(),
        mode,
        fallback_from: None,
        approximate: false,
        completion: "complete",
        total_files: 0,
        filtered_files: 0,
        files_searched: 0,
        files_with_matches: 0,
        next_file_offset: None,
        index_complete: true,
    }
}

pub(crate) const fn get_mode_name(mode: GrepMode) -> &'static str {
    match mode {
        GrepMode::PlainText => "plain",
        GrepMode::Regex => "regex",
        GrepMode::Fuzzy => "fuzzy",
    }
}
