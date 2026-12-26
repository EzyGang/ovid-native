use brush_parser::word::{
    self, DoubleQuotedTextKind, Parameter, ParameterExpr, ParameterTransformOp,
};

use crate::command::CommandError;
use crate::command::parse::Expansion;
use crate::command::parse::program::Reader;
use crate::command::parse::words::Context;

impl Reader<'_> {
    pub(super) fn read_parameter(
        &mut self,
        source: &str,
        expression: &ParameterExpr,
        context: Context,
    ) -> Result<Expansion, CommandError> {
        let expansion = self.read_parameter_expression(expression, context)?;
        // The value of `${!name}` can be the name of an index that the shell evaluates.
        let is_other = source.starts_with("${!")
            || matches!(
                expression,
                ParameterExpr::AssignDefaultValues { .. }
                    | ParameterExpr::Transform {
                        op: ParameterTransformOp::PromptExpand,
                        ..
                    }
            );
        Ok(if is_other {
            Expansion::Other
        } else {
            expansion
        })
    }

    /// Reads the texts in a parameter expansion that the shell expands.
    fn read_parameter_expression(
        &mut self,
        expression: &ParameterExpr,
        context: Context,
    ) -> Result<Expansion, CommandError> {
        match expression {
            ParameterExpr::Parameter { parameter, .. }
            | ParameterExpr::ParameterLength { parameter, .. }
            | ParameterExpr::Transform { parameter, .. } => self.read_index(parameter),
            ParameterExpr::AssignDefaultValues {
                parameter,
                default_value: word,
                ..
            }
            | ParameterExpr::UseDefaultValues {
                parameter,
                default_value: word,
                ..
            }
            | ParameterExpr::UseAlternativeValue {
                parameter,
                alternative_value: word,
                ..
            } => {
                let index = self.read_index(parameter)?;
                Ok(index.max(self.read_value(word.as_deref(), context)?))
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
                let index = self.read_index(parameter)?;
                Ok(index.max(self.read_own_word(word.as_deref(), context)?))
            }
            ParameterExpr::Substring {
                parameter,
                offset,
                length,
                ..
            } => {
                let index = self.read_index(parameter)?;
                let offset = self.read_expression(&offset.value)?;
                let length = length.as_ref().map(|length| length.value.as_str());
                let length = self.read_expression(length.unwrap_or_default())?;
                Ok(index.max(offset).max(length))
            }
            ParameterExpr::ReplaceSubstring {
                parameter,
                pattern,
                replacement,
                ..
            } => {
                let index = self.read_index(parameter)?;
                let pattern = self.read_own_word(Some(pattern), context)?;
                let replacement = self.read_own_word(replacement.as_deref(), context)?;
                Ok(index.max(pattern).max(replacement))
            }
            ParameterExpr::VariableNames { .. } | ParameterExpr::MemberKeys { .. } => {
                Ok(Expansion::Value)
            }
        }
    }

    fn read_index(&mut self, parameter: &Parameter) -> Result<Expansion, CommandError> {
        match parameter {
            Parameter::NamedWithIndex { index, .. } => {
                self.read_expression(index)?;
                Ok(Expansion::Other)
            }
            _ => Ok(Expansion::Value),
        }
    }

    /// Reads the value in an expansion such as `${name:-value}`. The quotes around the expansion
    /// also apply to the value.
    fn read_value(
        &mut self,
        source: Option<&str>,
        context: Context,
    ) -> Result<Expansion, CommandError> {
        if !context.is_quoted {
            return self.read_own_word(source, context);
        }

        let source = source.unwrap_or_default();
        let kind = if context.in_here_document {
            DoubleQuotedTextKind::WordInHereDocOrPrompt
        } else {
            DoubleQuotedTextKind::WordInDoubleQuotes
        };
        let pieces = word::parse_double_quoted_text(source, kind, self.options);
        Ok(self.read_pieces(source, pieces, context)?.expansion)
    }

    /// Reads a pattern or a message in an expansion, which has quotes of its own.
    fn read_own_word(
        &mut self,
        source: Option<&str>,
        context: Context,
    ) -> Result<Expansion, CommandError> {
        let source = source.unwrap_or_default();
        let context = Context {
            is_quoted: false,
            ..context
        };
        let pieces = word::parse(source, self.options);
        Ok(self.read_pieces(source, pieces, context)?.expansion)
    }
}
