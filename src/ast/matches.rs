use ast_grep_core::meta_var::MetaVariable;
use ast_grep_language::SupportLang;
use ovid_native_core::WorkspaceEntry;

use crate::ast::{
    language::get_canonical_name,
    types::{Capture, Match},
};
use crate::line_index::{LineIndex, SourceRange};

pub(crate) fn build_match<D>(
    candidate: &WorkspaceEntry,
    language: SupportLang,
    source: &str,
    lines: &LineIndex<'_>,
    matched: &ast_grep_core::NodeMatch<'_, D>,
    include_captures: bool,
) -> Match
where
    D: ast_grep_core::Doc,
{
    let captures = if include_captures {
        collect_captures(source, lines, matched)
    } else {
        Vec::new()
    };
    let range = lines.locate(matched.range());
    Match {
        path: candidate.relative.clone(),
        language: get_canonical_name(language),
        text: source[matched.range()].to_owned(),
        range,
        captures,
        source_lines: collect_matched_source_lines(lines, range),
    }
}

fn collect_matched_source_lines(lines: &LineIndex<'_>, range: SourceRange) -> Vec<(usize, String)> {
    let start = range.start.line;
    let ends_before_line = range.end.column == 1 && range.end.line > start;
    let end = range.end.line - usize::from(ends_before_line);
    (start..=end)
        .filter_map(|number| {
            let text = lines.get_line(number)?.lines().next()?;
            Some((number, text.to_owned()))
        })
        .collect()
}

fn collect_captures<D>(
    source: &str,
    lines: &LineIndex<'_>,
    matched: &ast_grep_core::NodeMatch<'_, D>,
) -> Vec<Capture>
where
    D: ast_grep_core::Doc,
{
    let environment = matched.get_env();
    let build_capture = |name, range: std::ops::Range<usize>| Capture {
        name,
        text: source[range.clone()].to_owned(),
        range: Some(lines.locate(range)),
    };
    let mut captures = environment
        .get_matched_variables()
        .filter_map(|variable| match variable {
            MetaVariable::Capture(name, _) => {
                let node = environment.get_match(&name)?;
                Some(build_capture(name, node.range()))
            }
            MetaVariable::MultiCapture(name) => {
                let nodes = environment.get_multiple_matches(&name);
                Some(match nodes.first().zip(nodes.last()) {
                    Some((first, last)) => {
                        build_capture(name, first.range().start..last.range().end)
                    }
                    None => Capture {
                        name,
                        text: String::new(),
                        range: None,
                    },
                })
            }
            MetaVariable::Dropped(_) | MetaVariable::Multiple => None,
        })
        .collect::<Vec<_>>();
    captures.sort_by(|left, right| left.name.cmp(&right.name));
    captures
}
