use brush_core::escape::{EscapeExpansionMode, expand_backslash_escapes};
use brush_parser::WordParseError;
use brush_parser::word::{self, WordPiece, WordPieceWithSource};

use crate::command::CommandError;
use crate::command::parse::nesting::check_brackets;
use crate::command::parse::program::Reader;
use crate::command::parse::{Expansion, ShellWord};

/// How the shell reads a text in a word. It decides which quotes the text can have.
#[derive(Clone, Copy, Default)]
pub(super) struct Context {
    pub(super) is_quoted: bool,
    pub(super) in_here_document: bool,
}

impl ShellWord {
    pub(crate) fn is_known(&self) -> bool {
        self.expansion == Expansion::None
    }

    pub(super) fn unlisted(source: &str) -> Self {
        Self {
            text: source.to_owned(),
            expansion: Expansion::Other,
        }
    }
}

impl Reader<'_> {
    /// Reads a word that can expand to many fields, such as an argument.
    pub(super) fn read_fields(&mut self, source: &str) -> Result<Vec<ShellWord>, CommandError> {
        let Some(words) = self.expand_braces(source)? else {
            return Ok(vec![self.read_word(source)?]);
        };

        words
            .iter()
            .map(|word| {
                check_brackets(word, true)?;
                let word = self.read_word(word)?;
                Ok(ShellWord {
                    expansion: word.expansion.max(Expansion::Pattern),
                    text: word.text,
                })
            })
            .collect()
    }

    pub(super) fn read_word(&mut self, source: &str) -> Result<ShellWord, CommandError> {
        self.read_pieces(
            source,
            word::parse(source, self.options),
            Context::default(),
        )
    }

    /// Reads an arithmetic expression, in which the shell expands the same as in a word.
    pub(super) fn read_expression(&mut self, source: &str) -> Result<Expansion, CommandError> {
        check_brackets(source, true)?;
        let word = self.read_word(source)?;
        // An index, a command or an assignment does more than to give a number.
        let is_number = !source.contains(['[', '`', '='])
            && !["$(", "++", "--"].iter().any(|part| source.contains(part));
        Ok(if is_number {
            word.expansion.max(Expansion::Value)
        } else {
            Expansion::Other
        })
    }

    pub(super) fn read_here_document(&mut self, body: &str) -> Result<ShellWord, CommandError> {
        let pieces = word::parse_heredoc(body, self.options);
        let context = Context {
            is_quoted: true,
            in_here_document: true,
        };
        self.read_pieces(body, pieces, context)
    }

    pub(super) fn read_pieces(
        &mut self,
        source: &str,
        pieces: Result<Vec<WordPieceWithSource>, WordParseError>,
        context: Context,
    ) -> Result<ShellWord, CommandError> {
        // The shell reports a word that it cannot parse, and runs neither the word nor its command.
        let Ok(pieces) = pieces else {
            return Ok(ShellWord::unlisted(source));
        };

        let mut word = ShellWord {
            text: String::with_capacity(source.len()),
            expansion: Expansion::None,
        };
        for piece in &pieces {
            self.read_piece(source, piece, context, &mut word)?;
        }
        Ok(word)
    }

    fn read_piece(
        &mut self,
        source: &str,
        piece: &WordPieceWithSource,
        context: Context,
        word: &mut ShellWord,
    ) -> Result<(), CommandError> {
        let piece_source = source
            .get(piece.start_index..piece.end_index)
            .unwrap_or_default();
        let (text, expansion) = match &piece.piece {
            WordPiece::Text(text) if !context.is_quoted && has_glob(text, source) => {
                (text.as_str(), Expansion::Pattern)
            }
            WordPiece::Text(text) | WordPiece::SingleQuotedText(text) => {
                (text.as_str(), Expansion::None)
            }
            WordPiece::EscapeSequence(text) => (
                text.strip_prefix('\\').unwrap_or(text.as_str()),
                Expansion::None,
            ),
            WordPiece::AnsiCQuotedText(text) => {
                match expand_backslash_escapes(text, EscapeExpansionMode::AnsiCQuotes) {
                    Ok((bytes, _)) => {
                        word.text.push_str(&String::from_utf8_lossy(&bytes));
                        return Ok(());
                    }
                    Err(_) => (piece_source, Expansion::Other),
                }
            }
            WordPiece::DoubleQuotedSequence(pieces)
            | WordPiece::GettextDoubleQuotedSequence(pieces) => {
                let context = Context {
                    is_quoted: true,
                    ..context
                };
                return pieces
                    .iter()
                    .try_for_each(|piece| self.read_piece(source, piece, context, word));
            }
            WordPiece::TildeExpansion(_) => (piece_source, Expansion::Pattern),
            WordPiece::ParameterExpansion(expression) => {
                let expansion = self
                    .descend(|reader| reader.read_parameter(piece_source, expression, context))?;
                (piece_source, expansion)
            }
            WordPiece::CommandSubstitution(text)
            | WordPiece::BackquotedCommandSubstitution(text) => {
                (piece_source, self.read_substitution(text)?)
            }
            WordPiece::ArithmeticExpression(expression) => {
                let expansion = self.descend(|reader| reader.read_expression(&expression.value))?;
                (piece_source, expansion)
            }
        };

        word.text.push_str(text);
        word.expansion = word.expansion.max(expansion);
        Ok(())
    }
}

/// Returns true when the shell can read a part of an unquoted text as a glob.
fn has_glob(text: &str, word: &str) -> bool {
    text.contains(['*', '?'])
        || (text.contains('[') && word.contains(']'))
        || ["@(", "!(", "+("].iter().any(|open| text.contains(open))
}
