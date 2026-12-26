use brush_parser::word::{self, DoubleQuotedTextKind, Parameter, ParameterExpr};

use crate::command::CommandError;
use crate::command::parse::program::Reader;
use crate::command::parse::words::Context;

impl Reader<'_> {
    /// Reads the texts in a parameter expansion that the shell expands.
    pub(super) fn read_parameter_expression(
        &mut self,
        expression: &ParameterExpr,
        context: Context,
    ) -> Result<(), CommandError> {
        match expression {
            ParameterExpr::Parameter { parameter, .. }
            | ParameterExpr::ParameterLength { parameter, .. }
            | ParameterExpr::Transform { parameter, .. } => self.read_index(parameter),
            ParameterExpr::UseDefaultValues {
                parameter,
                default_value: word,
                ..
            }
            | ParameterExpr::AssignDefaultValues {
                parameter,
                default_value: word,
                ..
            }
            | ParameterExpr::UseAlternativeValue {
                parameter,
                alternative_value: word,
                ..
            } => {
                self.read_index(parameter)?;
                self.read_value(word.as_deref().unwrap_or_default(), context)
            }
            ParameterExpr::IndicateErrorIfNullOrUnset {
                parameter,
                error_message: word,
                ..
            }
            | ParameterExpr::RemoveSmallestSuffixPattern {
                parameter,
                pattern: word,
                ..
            }
            | ParameterExpr::RemoveLargestSuffixPattern {
                parameter,
                pattern: word,
                ..
            }
            | ParameterExpr::RemoveSmallestPrefixPattern {
                parameter,
                pattern: word,
                ..
            }
            | ParameterExpr::RemoveLargestPrefixPattern {
                parameter,
                pattern: word,
                ..
            }
            | ParameterExpr::UppercaseFirstChar {
                parameter,
                pattern: word,
                ..
            }
            | ParameterExpr::UppercasePattern {
                parameter,
                pattern: word,
                ..
            }
            | ParameterExpr::LowercaseFirstChar {
                parameter,
                pattern: word,
                ..
            }
            | ParameterExpr::LowercasePattern {
                parameter,
                pattern: word,
                ..
            } => {
                self.read_index(parameter)?;
                self.read_own_word(word.as_deref().unwrap_or_default(), context)
            }
            ParameterExpr::Substring {
                parameter,
                offset,
                length,
                ..
            } => {
                self.read_index(parameter)?;
                self.read_expression(&offset.value)?;
                let length = length.as_ref().map(|length| length.value.as_str());
                self.read_expression(length.unwrap_or_default())
            }
            ParameterExpr::ReplaceSubstring {
                parameter,
                pattern,
                replacement,
                ..
            } => {
                self.read_index(parameter)?;
                self.read_own_word(pattern, context)?;
                self.read_own_word(replacement.as_deref().unwrap_or_default(), context)
            }
            ParameterExpr::VariableNames { .. } | ParameterExpr::MemberKeys { .. } => Ok(()),
        }
    }

    fn read_index(&mut self, parameter: &Parameter) -> Result<(), CommandError> {
        match parameter {
            Parameter::NamedWithIndex { index, .. } => self.read_expression(index),
            _ => Ok(()),
        }
    }

    /// Reads the value in an expansion such as `${name:-value}`. The quotes around the expansion
    /// also apply to the value.
    fn read_value(&mut self, source: &str, context: Context) -> Result<(), CommandError> {
        if !context.is_quoted {
            return self.read_own_word(source, context);
        }

        let kind = if context.in_here_document {
            DoubleQuotedTextKind::WordInHereDocOrPrompt
        } else {
            DoubleQuotedTextKind::WordInDoubleQuotes
        };
        let pieces = word::parse_double_quoted_text(source, kind, self.options);
        self.read_pieces(source, pieces, context).map(drop)
    }

    /// Reads a pattern or a message in an expansion, which has quotes of its own.
    fn read_own_word(&mut self, source: &str, context: Context) -> Result<(), CommandError> {
        let context = Context {
            is_quoted: false,
            ..context
        };
        self.read_pieces(source, word::parse(source, self.options), context)
            .map(drop)
    }
}
