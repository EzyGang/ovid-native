use brush_parser::Token;

use crate::command::CommandError;
use crate::command::parse::{MAX_NESTING, build_nesting_error};

/// Rejects tokens that would make the parser recurse too deeply or run for an exponential time.
pub(super) fn check_nesting(tokens: &[Token]) -> Result<(), CommandError> {
    let mut nesting = Nesting::default();
    for token in tokens {
        match token {
            Token::Word(text, _) => {
                check_brackets(text, starts_with_index(text))?;
                nesting.note_word(text);
            }
            Token::Operator(text, _) => nesting.note_operator(text),
        }
        nesting.check()?;
    }
    Ok(())
}

/// Tracks the open compound commands of the tokens read so far.
struct Nesting<'a> {
    /// The word or operator that closes each open construct.
    closers: Vec<&'static str>,
    /// Open parentheses without regard to other constructs, as an arithmetic command reads them.
    parens: usize,
    starts_command: bool,
    previous: &'a str,
}

impl Default for Nesting<'_> {
    fn default() -> Self {
        Self {
            closers: Vec::new(),
            parens: 0,
            starts_command: true,
            previous: "",
        }
    }
}

impl<'a> Nesting<'a> {
    fn note_word(&mut self, text: &'a str) {
        if self.closers.contains(&"]]") {
            match text {
                "!" => self.closers.push(""),
                "]]" => self.close("]]"),
                _ => (),
            }
            return;
        }

        let opened = match text {
            "{" => Some("}"),
            "if" => Some("fi"),
            "case" => Some("esac"),
            "for" | "while" | "until" => Some("done"),
            "[[" => Some("]]"),
            "coproc" => Some(""),
            _ => None,
        };
        match opened {
            Some(closer) if self.starts_command => self.closers.push(closer),
            _ => self.close(text),
        }
        self.starts_command = matches!(self.previous, "function" | "coproc")
            || matches!(
                text,
                "!" | "{"
                    | "do"
                    | "elif"
                    | "else"
                    | "if"
                    | "then"
                    | "time"
                    | "-p"
                    | "until"
                    | "while"
                    | "coproc"
                    | "function"
            );
        self.previous = text;
    }

    fn note_operator(&mut self, text: &'a str) {
        match text {
            "(" => {
                self.parens += 1;
                self.closers.push(")");
            }
            ")" => {
                self.parens = self.parens.saturating_sub(1);
                // The `)` after a pattern of `case` closes no parenthesis.
                let open = self
                    .closers
                    .iter()
                    .rposition(|c| matches!(*c, ")" | "esac"));
                if let Some(index) = open.filter(|index| self.closers[*index] == ")") {
                    self.closers.truncate(index);
                }
            }
            "&&" | "||" if self.closers.contains(&"]]") => self.closers.push(""),
            _ => (),
        }
        self.starts_command = true;
        self.previous = text;
    }

    fn close(&mut self, text: &str) {
        if text.is_empty() {
            return;
        }
        if let Some(index) = self.closers.iter().rposition(|closer| *closer == text) {
            self.closers.truncate(index);
        }
    }

    fn check(&self) -> Result<(), CommandError> {
        // The parser reads the content of a parenthesis or of the last `case` item twice, so its
        // time doubles with each level.
        let doubled = self
            .closers
            .iter()
            .filter(|closer| matches!(**closer, ")" | "esac"))
            .count();
        if self.closers.len() > MAX_NESTING || doubled.max(self.parens) > 8 {
            return Err(build_nesting_error());
        }
        Ok(())
    }
}

/// Counts the brackets of a word that the word parser reads recursively. In arithmetic, each `[`
/// can start an index.
///
/// A bracket stays open when its closing character can be text for the parser. So the count is
/// never lower than the real nesting.
pub(super) fn check_brackets(word: &str, is_arithmetic: bool) -> Result<(), CommandError> {
    let bytes = word.as_bytes();
    // The closing characters of the open brackets. Only those after the first `settled` can close.
    let mut open: Vec<u8> = Vec::new();
    let mut settled = 0;
    let mut index = 0;
    while let Some(byte) = bytes.get(index) {
        let rest = &bytes[index + 1..];
        let is_nested = is_arithmetic || !open.is_empty();
        let mut len = 1;
        match byte {
            b'$' if rest.starts_with(b"{") => {
                open.push(b'}');
                len = 2;
            }
            b'$' if rest.starts_with(b"((") => {
                open.push(b')');
                len = 2;
            }
            // The tokenizer finds the end of these, so they add no recursion. Their text can
            // contain closing characters without opening ones.
            b'$' if rest.starts_with(b"(") || rest.starts_with(b"[") => {
                settled = open.len();
                len = 2;
            }
            b'(' if is_nested => open.push(b')'),
            b'[' if is_nested => open.push(b']'),
            b'\'' | b'"' => match get_plain_len(rest, *byte) {
                Some(plain) => len = plain + 2,
                None => settled = open.len(),
            },
            b'\\' => {
                settled = open.len();
                len = 2;
            }
            b'`' => settled = open.len(),
            _ if open.len() > settled => {
                open.pop_if(|closer| closer == byte);
            }
            _ => (),
        }
        // The parser reads an index without an end twice, so its time doubles with each level.
        let indexes = open.iter().filter(|closer| **closer == b']').count();
        if open.len() > MAX_NESTING || indexes > 8 {
            return Err(build_nesting_error());
        }
        index += len;
    }
    Ok(())
}

/// Returns the length of a quoted text that has no bracket, quote or escape in it.
fn get_plain_len(rest: &[u8], quote: u8) -> Option<usize> {
    let len = rest
        .iter()
        .position(|byte| b"()[]{}'\"\\`".contains(byte))?;
    (rest[len] == quote).then_some(len)
}

/// Returns true when the parser reads the start of a word as an array element that gets a value.
fn starts_with_index(word: &str) -> bool {
    word.trim_start_matches(|character: char| character.is_ascii_alphanumeric() || character == '_')
        .starts_with('[')
}
