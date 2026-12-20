use crate::workspace::WorkspaceError;
use crate::workspace::hashline_types::{HashlineOperation, ResolvedHashlineOperation};

/// The lines that the replacing and cutting statements of one section remove.
#[derive(Default)]
pub(crate) struct DestructiveRanges<'a> {
    ranges: Vec<((usize, usize), &'a HashlineOperation)>,
}

impl<'a> DestructiveRanges<'a> {
    /// Adds the lines that `resolved` removes, or names both statements when the lines overlap.
    pub(crate) fn insert(
        &mut self,
        path: &str,
        resolved: &ResolvedHashlineOperation,
        operation: &'a HashlineOperation,
    ) -> Result<(), WorkspaceError> {
        let range = match resolved {
            ResolvedHashlineOperation::Put {
                remove: Some(range),
                ..
            } => *range,
            ResolvedHashlineOperation::Cut { start, end, .. } => (*start, *end),
            ResolvedHashlineOperation::Put { remove: None, .. } => return Ok(()),
        };
        let overlap = self
            .ranges
            .iter()
            .find(|(other, _)| range.0 <= other.1 && other.0 <= range.1);
        if let Some(((start, end), other)) = overlap {
            return Err(WorkspaceError::Patch(format!(
                "Hashline statements overlap in {path}: {} covers lines {start}-{end}, and {} covers \
                 lines {}-{}. A line can change in one statement only. Merge the two statements into \
                 one, or drop one of them. A PUT range already deletes the lines that it replaces.",
                format_statement(other),
                format_statement(operation),
                range.0,
                range.1,
            )));
        }

        self.ranges.push((range, operation));
        Ok(())
    }
}

fn format_statement(operation: &HashlineOperation) -> String {
    let keyword = if operation.kind.starts_with("cut") {
        "CUT"
    } else {
        "PUT"
    };
    let anchor = |line: Option<usize>, hash: Option<&str>| {
        format!("{}:{}", line.unwrap_or_default(), hash.unwrap_or_default())
    };
    let start = anchor(operation.start, operation.start_hash.as_deref());
    match operation.kind.as_str() {
        "put_block" | "cut_block" => format!("{keyword} {start}*"),
        _ if operation.end == operation.start => format!("{keyword} {start}"),
        _ => format!(
            "{keyword} {start}.={}",
            anchor(operation.end, operation.end_hash.as_deref())
        ),
    }
}
