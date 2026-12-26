use brush_parser::word::{self, BraceExpressionMember, BraceExpressionOrText, WordPiece};

use crate::command::CommandError;
use crate::command::parse::program::Reader;
use crate::command::parse::{MAX_NESTING, build_nesting_error};

impl Reader<'_> {
    /// Returns the words that brace expansion makes of a word, or `None` when it has no braces to
    /// expand. A sequence such as `{1..1000}` gives at most its first 64 members.
    pub(super) fn expand_braces(
        &mut self,
        word: &str,
    ) -> Result<Option<Vec<String>>, CommandError> {
        if !word.contains('{') {
            return Ok(None);
        }
        // The brace parser recurses at each brace without quotes.
        let braces = match word::parse(word, self.options) {
            Ok(pieces) => pieces
                .iter()
                .map(|piece| match &piece.piece {
                    WordPiece::Text(text) => text.matches('{').count(),
                    _ => 0,
                })
                .sum(),
            Err(_) => word.matches('{').count(),
        };
        if braces > MAX_NESTING {
            return Err(build_nesting_error());
        }

        let pieces = match word::parse_brace_expansions(word, self.options) {
            Ok(Some(pieces)) => pieces,
            // The shell keeps a word as it is when it cannot parse the braces.
            Ok(None) | Err(_) => return Ok(None),
        };
        if !pieces
            .iter()
            .any(|piece| matches!(piece, BraceExpressionOrText::Expr(_)))
        {
            return Ok(None);
        }

        let mut words = self.combine_pieces(&pieces)?;
        // The shell passes no word for an alternative that expands to nothing.
        words.retain(|word| !word.is_empty());
        Ok(Some(words))
    }

    fn combine_pieces(
        &mut self,
        pieces: &[BraceExpressionOrText],
    ) -> Result<Vec<String>, CommandError> {
        let mut words = vec![String::new()];
        for piece in pieces {
            let endings = match piece {
                BraceExpressionOrText::Text(text) => vec![text.clone()],
                BraceExpressionOrText::Expr(members) => {
                    let mut endings = Vec::new();
                    for member in members {
                        endings.extend(self.expand_member(member)?);
                    }
                    endings
                }
            };
            self.spend_expansion(&words, &endings)?;
            words = words
                .iter()
                .flat_map(|word| endings.iter().map(move |ending| format!("{word}{ending}")))
                .collect();
        }
        Ok(words)
    }

    fn expand_member(
        &mut self,
        member: &BraceExpressionMember,
    ) -> Result<Vec<String>, CommandError> {
        match member {
            BraceExpressionMember::Child(pieces) => self.combine_pieces(pieces),
            BraceExpressionMember::NumberSequence {
                start,
                end,
                increment,
                zero_padded_width,
            } => {
                let width = zero_padded_width.unwrap_or_default();
                Ok(list_sequence(*start, *end, *increment)
                    .map(|number| format!("{number:0width$}"))
                    .collect())
            }
            BraceExpressionMember::CharSequence {
                start,
                end,
                increment,
            } => {
                let (start, end) = (u32::from(*start), u32::from(*end));
                Ok(list_sequence(start.into(), end.into(), *increment)
                    .filter_map(|code| char::from_u32(u32::try_from(code).ok()?))
                    .map(String::from)
                    .collect())
            }
        }
    }

    /// Counts the text that a combination makes, because each pair of braces can double it.
    fn spend_expansion(
        &mut self,
        words: &[String],
        endings: &[String],
    ) -> Result<(), CommandError> {
        let count_bytes = |texts: &[String]| texts.iter().map(|text| text.len() + 1).sum::<usize>();
        let expanded =
            (words.len() * count_bytes(endings)).saturating_add(endings.len() * count_bytes(words));
        self.expansion_bytes = self.expansion_bytes.saturating_add(expanded);
        if self.expansion_bytes > 65_536 {
            return Err(CommandError::ParseLimit(
                "command text has too many brace expansions".to_owned(),
            ));
        }
        Ok(())
    }
}

fn list_sequence(start: i64, end: i64, increment: i64) -> impl Iterator<Item = i64> {
    let step = increment.unsigned_abs().max(1);
    std::iter::successors(Some(start), move |number| {
        if start <= end {
            number
                .checked_add_unsigned(step)
                .filter(|next| *next <= end)
        } else {
            number
                .checked_sub_unsigned(step)
                .filter(|next| *next >= end)
        }
    })
    .take(64)
}
