use brush_parser::ast::{
    Assignment, AssignmentName, AssignmentValue, CommandPrefixOrSuffixItem, CompoundList,
    IoFileRedirectKind, IoFileRedirectTarget, IoRedirect, SimpleCommand as SimpleNode, Word,
};

use crate::command::CommandError;
use crate::command::parse::program::Reader;
use crate::command::parse::{Expansion, Redirects, ShellWord, SimpleCommand};

impl Reader<'_> {
    pub(super) fn read_simple(&mut self, simple: &SimpleNode) -> Result<(), CommandError> {
        // The commands in its substitutions come after the command, so it takes its place first.
        let index = self.output.commands.len();
        self.output.commands.push(SimpleCommand::default());
        let mut command = SimpleCommand {
            shell: self.shell,
            is_piped: self.is_piped,
            ..SimpleCommand::default()
        };

        for item in simple.prefix.iter().flat_map(|prefix| &prefix.0) {
            self.read_item(item, &mut command)?;
        }
        if let Some(name) = &simple.word_or_name {
            command.words.extend(self.read_fields(&name.value)?);
        }
        for item in simple.suffix.iter().flat_map(|suffix| &suffix.0) {
            self.read_item(item, &mut command)?;
        }

        self.output.commands[index] = command;
        Ok(())
    }

    pub(super) fn read_redirect(
        &mut self,
        redirect: &IoRedirect,
        redirects: &mut Redirects,
    ) -> Result<(), CommandError> {
        match redirect {
            IoRedirect::File(_, kind, target) => {
                if let Some(target) = self.read_target(target)? {
                    redirects.files.push((get_operator(kind), target));
                }
            }
            IoRedirect::OutputAndError(word, append) => {
                let operator = if *append { "&>>" } else { "&>" };
                redirects.files.push((operator, self.read_field(word)?));
            }
            IoRedirect::HereString(_, word) => {
                redirects.here_texts.push(self.read_word(&word.value)?);
            }
            IoRedirect::HereDocument(_, document) => {
                let text = if document.requires_expansion {
                    self.read_here_document(&document.doc.value)?
                } else {
                    ShellWord {
                        text: document.doc.value.clone(),
                        expansion: Expansion::None,
                    }
                };
                redirects.here_texts.push(text);
            }
        }
        Ok(())
    }

    fn read_item(
        &mut self,
        item: &CommandPrefixOrSuffixItem,
        command: &mut SimpleCommand,
    ) -> Result<(), CommandError> {
        match item {
            CommandPrefixOrSuffixItem::IoRedirect(redirect) => {
                self.read_redirect(redirect, &mut command.redirects)
            }
            CommandPrefixOrSuffixItem::Word(word) => {
                command.words.extend(self.read_fields(&word.value)?);
                Ok(())
            }
            CommandPrefixOrSuffixItem::AssignmentWord(assignment, word) => {
                if command.words.is_empty() {
                    let word = self.read_assignment(assignment, word)?;
                    command.assignments.push(word);
                    return Ok(());
                }

                let mut words = self.read_fields(&word.value)?;
                // A builtin such as `export` expands the value as an assignment.
                let expansion = match assignment.value {
                    AssignmentValue::Array(_) => Expansion::Other,
                    AssignmentValue::Scalar(_) if word.value.contains('~') => Expansion::Pattern,
                    AssignmentValue::Scalar(_) => Expansion::None,
                };
                for word in &mut words {
                    word.expansion = word.expansion.max(expansion);
                }
                command.words.extend(words);
                Ok(())
            }
            CommandPrefixOrSuffixItem::ProcessSubstitution(_, substitution) => {
                command.words.push(ShellWord::unlisted(&item.to_string()));
                self.read_process_substitution(&substitution.list)
            }
        }
    }

    fn read_assignment(
        &mut self,
        assignment: &Assignment,
        word: &Word,
    ) -> Result<ShellWord, CommandError> {
        match (&assignment.name, &assignment.value) {
            (AssignmentName::VariableName(_), AssignmentValue::Scalar(_)) => {
                return self.read_word(&word.value);
            }
            (AssignmentName::ArrayElementName(_, index), AssignmentValue::Scalar(value)) => {
                let index = self.read_word(index)?;
                if index.is_known() {
                    // The shell expands an index again after it removed the quotes.
                    self.read_expression(&index.text)?;
                }
                self.read_word(&value.value)?;
            }
            // The shell rejects a list as the value of one element.
            (_, AssignmentValue::Array(elements)) => {
                for (key, value) in elements {
                    if let Some(key) = key {
                        self.read_word(&key.value)?;
                    }
                    self.read_fields(&value.value)?;
                }
            }
        }
        Ok(ShellWord::unlisted(&word.value))
    }

    /// Returns the file that a redirection opens, or `None` when it uses an open descriptor.
    fn read_target(
        &mut self,
        target: &IoFileRedirectTarget,
    ) -> Result<Option<ShellWord>, CommandError> {
        match target {
            IoFileRedirectTarget::Fd(_) => Ok(None),
            IoFileRedirectTarget::Filename(word) => self.read_field(word).map(Some),
            IoFileRedirectTarget::Duplicate(word) => {
                let word = self.read_field(word)?;
                let descriptor = word.text.strip_suffix('-').unwrap_or(&word.text);
                let is_open =
                    word.is_known() && descriptor.bytes().all(|byte| byte.is_ascii_digit());
                Ok((!is_open).then_some(word))
            }
            IoFileRedirectTarget::ProcessSubstitution(_, substitution) => {
                self.read_process_substitution(&substitution.list)?;
                Ok(Some(ShellWord::unlisted(&target.to_string())))
            }
        }
    }

    fn read_process_substitution(&mut self, list: &CompoundList) -> Result<(), CommandError> {
        self.descend(|reader| reader.read_in_subshell(|reader| reader.read_list(list)))
    }

    /// Reads a word that the shell accepts only when it expands to one field.
    fn read_field(&mut self, word: &Word) -> Result<ShellWord, CommandError> {
        let mut fields = self.read_fields(&word.value)?;
        Ok(match fields.pop() {
            Some(field) if fields.is_empty() => field,
            _ => ShellWord::unlisted(&word.value),
        })
    }
}

const fn get_operator(kind: &IoFileRedirectKind) -> &'static str {
    match kind {
        IoFileRedirectKind::Read => "<",
        IoFileRedirectKind::Write => ">",
        IoFileRedirectKind::Append => ">>",
        IoFileRedirectKind::ReadAndWrite => "<>",
        IoFileRedirectKind::Clobber => ">|",
        IoFileRedirectKind::DuplicateInput => "<&",
        IoFileRedirectKind::DuplicateOutput => ">&",
    }
}
