use chardetng::{EncodingDetector, Iso2022JpDetection, Utf8Detection};
use encoding_rs::{CoderResult, Encoding};
use ovid_native_core::WorkControl;
use pyo3::pyclass;

use crate::documents::{DocumentError, DocumentsState};

/// How a documents operation selected the encoding of a text.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum EncodingSource {
    Bom,
    Label,
    Utf8,
    Detected,
}

/// The decoded text of one file. `source` is the [`EncodingSource::name`] of the encoding choice.
#[pyclass(frozen, skip_from_py_object, get_all, name = "NativeDecodedText")]
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct DecodedText {
    pub path: String,
    pub encoding: &'static str,
    pub source: &'static str,
    pub text: String,
    pub truncated: bool,
    pub malformed: bool,
}

/// The encoding of a byte sequence and the length of its byte order mark.
#[derive(Clone, Copy, Debug)]
pub(crate) struct DetectedEncoding {
    pub encoding: &'static Encoding,
    pub source: EncodingSource,
    bom_length: usize,
}

/// Decodes a contained file with the encoding that `label` names, or with the detected encoding.
pub(crate) fn decode_text(
    state: &DocumentsState,
    path: &str,
    label: Option<&str>,
    control: &WorkControl,
) -> Result<DecodedText, DocumentError> {
    let input = state.read_input(path, control)?;
    let detected = match label {
        Some(label) => DetectedEncoding::for_label(label)?,
        None => DetectedEncoding::detect(&input.bytes, control)?,
    };
    let (text, truncated, malformed) =
        detected.decode(&input.bytes, state.limits().max_text_chars, control)?;

    Ok(DecodedText {
        path: input.path,
        encoding: detected.encoding.name(),
        source: detected.source.name(),
        text,
        truncated,
        malformed,
    })
}

impl EncodingSource {
    pub(crate) fn name(self) -> &'static str {
        ["bom", "label", "utf-8", "detected"][self as usize]
    }
}

impl DetectedEncoding {
    fn for_label(label: &str) -> Result<Self, DocumentError> {
        let encoding = Encoding::for_label(label.trim().as_bytes()).ok_or_else(|| {
            DocumentError::Configuration(format!("unknown encoding label: {label}"))
        })?;

        Ok(Self {
            encoding,
            source: EncodingSource::Label,
            bom_length: 0,
        })
    }

    /// Selects the encoding of a byte order mark, then UTF-8, then the `chardetng` guess.
    pub(crate) fn detect(bytes: &[u8], control: &WorkControl) -> Result<Self, DocumentError> {
        if let Some((encoding, bom_length)) = Encoding::for_bom(bytes) {
            return Ok(Self {
                encoding,
                source: EncodingSource::Bom,
                bom_length,
            });
        }
        if std::str::from_utf8(bytes).is_ok() {
            return Ok(Self {
                encoding: encoding_rs::UTF_8,
                source: EncodingSource::Utf8,
                bom_length: 0,
            });
        }

        let mut detector = EncodingDetector::new(Iso2022JpDetection::Deny);
        for chunk in bytes.chunks(DECODE_CHUNK) {
            control.checkpoint()?;
            detector.feed(chunk, false);
        }
        detector.feed(&[], true);

        Ok(Self {
            encoding: detector.guess(None, Utf8Detection::Allow),
            source: EncodingSource::Detected,
            bom_length: 0,
        })
    }

    /// Decodes `bytes` in chunks and keeps at most `max_chars` characters.
    ///
    /// Returns the text, `true` when the text is truncated, and `true` when malformed input was
    /// replaced with `U+FFFD`.
    pub(crate) fn decode(
        &self,
        bytes: &[u8],
        max_chars: usize,
        control: &WorkControl,
    ) -> Result<(String, bool, bool), DocumentError> {
        let mut decoder = match self.source {
            EncodingSource::Label => self.encoding.new_decoder_with_bom_removal(),
            _ => self.encoding.new_decoder_without_bom_handling(),
        };
        let body = bytes.get(self.bom_length..).unwrap_or_default();
        let mut text = String::new();
        let mut remaining = max_chars;
        let mut malformed = false;
        let mut offset = 0_usize;
        loop {
            control.checkpoint()?;
            let end = offset.saturating_add(DECODE_CHUNK).min(body.len());
            let last = end == body.len();
            let chunk = &body[offset..end];
            text.reserve(chunk.len().saturating_mul(3).saturating_add(16));
            let start = text.len();
            let (result, read, replaced) = decoder.decode_to_string(chunk, &mut text, last);
            malformed |= replaced;
            offset += read;
            let added = text[start..].chars().count();
            if added > remaining {
                let keep = text[start..]
                    .char_indices()
                    .nth(remaining)
                    .map_or(text.len(), |(index, _)| start + index);
                text.truncate(keep);
                return Ok((text, true, malformed));
            }
            remaining -= added;
            if last && result == CoderResult::InputEmpty {
                return Ok((text, false, malformed));
            }
        }
    }
}

const DECODE_CHUNK: usize = 64 * 1024;
