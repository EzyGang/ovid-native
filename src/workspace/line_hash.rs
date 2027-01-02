use ovid_native_core::RenderedLine;
use xxhash_rust::xxh32::xxh32;

pub(crate) fn render_line(number: usize, text: String) -> RenderedLine {
    RenderedLine {
        number,
        short_hash: format_line_hash(&text),
        text,
    }
}

/// Returns the two hexadecimal digits that a reader sees next to a line.
pub(crate) fn format_line_hash(line: &str) -> String {
    format!("{:02X}", xxh32(line.as_bytes(), 0) & 0xff)
}
