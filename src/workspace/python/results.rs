use ovid_native_core::{LineEnding, ObservationReceipt, RenderedLine};

use crate::python_boundary::native_tuples;
use crate::workspace::{
    DiffRow, DiffRowKind, EditResult, FileChange, FileDiff, PostEditSource,
    WorkspaceDirectoryEntry, WorkspaceDirectoryRead, WorkspaceDirectoryTreeLine,
    WorkspaceDirectoryTreeRead, WorkspaceFileRead, WorkspaceTextSerialization,
};

pub(super) type NativeObservationReceipt = (String, String, String, u64, Vec<(usize, usize)>, bool);
pub(super) type NativeRenderedLine = (usize, String, String);

native_tuples! {
    WorkspaceTextSerialization {
        bom,
        line_ending => match line_ending {
            LineEnding::Lf => "lf",
            LineEnding::CrLf => "crlf",
            LineEnding::Cr => "cr",
        },
        terminal_newline,
    }
    WorkspaceFileRead {
        path,
        observation => observation.map(convert_receipt),
        lines => convert_lines(lines),
        total_lines,
        complete_presentation,
        editable,
        total_bytes,
        observation_limit,
        serialization,
    }
    WorkspaceDirectoryRead { path, entries, truncated }
    WorkspaceDirectoryEntry { path, kind, size }
    WorkspaceDirectoryTreeRead {
        path,
        lines,
        child_limit,
        scanned_entries,
        limited_directories,
        omitted_entries,
        scan_truncated,
    }
    WorkspaceDirectoryTreeLine { depth, name, kind, omitted_entries }
    EditResult {
        mode,
        mode_generation,
        policy_generation,
        changes,
        post_edit_sources,
        preflight_complete,
        commit_complete,
        matching_strategy,
        confidence,
    }
    FileChange {
        path,
        operation,
        destination,
        before_sha256,
        after_sha256,
        observation => observation.map(convert_receipt),
        file_generation,
        revision,
        diff,
    }
    FileDiff { removed, added, rows }
    DiffRow {
        kind => match kind {
            DiffRowKind::Removed => "removed",
            DiffRowKind::Added => "added",
        },
        line,
        text,
    }
    PostEditSource {
        path,
        observation => convert_receipt(observation),
        lines => convert_lines(lines),
        complete_presentation,
    }
}

pub(super) fn convert_receipt(receipt: ObservationReceipt) -> NativeObservationReceipt {
    (
        receipt.path,
        receipt.tag,
        receipt.content_sha256,
        receipt.generation,
        receipt
            .visible_ranges
            .into_iter()
            .map(|range| (range.start, range.end))
            .collect(),
        receipt.complete_presentation,
    )
}

pub(super) fn convert_lines(lines: Vec<RenderedLine>) -> Vec<NativeRenderedLine> {
    lines
        .into_iter()
        .map(|line| (line.number, line.short_hash, line.text))
        .collect()
}
