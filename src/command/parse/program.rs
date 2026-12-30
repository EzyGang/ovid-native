use brush_parser::ParserOptions;
use brush_parser::ast::{
    AndOr, AndOrList, CaseClauseCommand, Command, CompoundCommand as CompoundNode, CompoundList,
    ExtendedTestExpr, ForClauseCommand, IfClauseCommand, Pipeline, RedirectList, SeparatorOperator,
    Word,
};

use crate::command::CommandError;
use crate::command::parse::nesting::check_nesting;
use crate::command::parse::{
    CompoundCommand, Expansion, MAX_NESTING, ParsedCommand, Redirects, ShellWord,
    build_nesting_error,
};

/// Reads the syntax tree of a text and of each text in it that the shell can run.
pub(super) struct Reader<'a> {
    pub(super) options: &'a ParserOptions,
    pub(super) output: ParsedCommand,
    /// The text that brace expansion made so far, in all words.
    pub(super) expansion_bytes: usize,
    /// The place of the current shell in `ParsedCommand::shells`.
    pub(super) shell: usize,
    pub(super) is_piped: bool,
    depth: usize,
}

impl<'a> Reader<'a> {
    pub(super) fn new(options: &'a ParserOptions) -> Self {
        Self {
            options,
            output: ParsedCommand {
                shells: vec![0],
                ..ParsedCommand::default()
            },
            expansion_bytes: 0,
            shell: 0,
            is_piped: false,
            depth: 0,
        }
    }

    pub(super) fn read_text(&mut self, text: &str) -> Result<(), CommandError> {
        let tokens = brush_parser::uncached_tokenize_str(text, &self.options.tokenizer_options())
            .map_err(|error| CommandError::Syntax(error.to_string()))?;
        check_nesting(&tokens)?;
        let program = brush_parser::parse_tokens(&tokens, self.options)
            .map_err(|error| CommandError::Syntax(error.to_string()))?;
        program
            .complete_commands
            .iter()
            .try_for_each(|list| self.read_list(list))
    }

    /// Reads the text of a command substitution, which the shell parses only when it runs it.
    pub(super) fn read_substitution(&mut self, text: &str) -> Result<Expansion, CommandError> {
        match self.descend(|reader| reader.read_in_subshell(|reader| reader.read_text(text))) {
            Ok(()) => Ok(Expansion::Value),
            Err(CommandError::Syntax(_)) => {
                self.output.rejected_texts.push(text.to_owned());
                Ok(Expansion::Other)
            }
            Err(error) => Err(error),
        }
    }

    pub(super) fn descend<F, T>(&mut self, read: F) -> Result<T, CommandError>
    where
        F: FnOnce(&mut Self) -> Result<T, CommandError>,
    {
        if self.depth == MAX_NESTING {
            return Err(build_nesting_error());
        }
        self.depth += 1;
        let result = read(self);
        self.depth -= 1;
        result
    }

    /// Reads commands whose changes to the shell, such as another folder, end with them.
    pub(super) fn read_in_subshell<F>(&mut self, read: F) -> Result<(), CommandError>
    where
        F: FnOnce(&mut Self) -> Result<(), CommandError>,
    {
        let outer = self.shell;
        self.shell = self.output.shells.len();
        self.output.shells.push(outer);
        let result = read(self);
        self.shell = outer;
        result
    }

    pub(super) fn read_list(&mut self, list: &CompoundList) -> Result<(), CommandError> {
        list.0.iter().try_for_each(|item| match item.1 {
            SeparatorOperator::Async => {
                self.read_in_subshell(|reader| reader.read_pipelines(&item.0))
            }
            SeparatorOperator::Sequence => self.read_pipelines(&item.0),
        })
    }

    fn read_pipelines(&mut self, list: &AndOrList) -> Result<(), CommandError> {
        self.read_pipeline(&list.first)?;
        list.additional.iter().try_for_each(|next| match next {
            AndOr::And(pipeline) | AndOr::Or(pipeline) => self.read_pipeline(pipeline),
        })
    }

    fn read_pipeline(&mut self, pipeline: &Pipeline) -> Result<(), CommandError> {
        if let [command] = pipeline.seq.as_slice() {
            return self.read_command(command);
        }

        let outer = self.is_piped;
        let result = pipeline
            .seq
            .iter()
            .enumerate()
            .try_for_each(|(index, command)| {
                self.is_piped = outer || index > 0;
                self.read_in_subshell(|reader| reader.read_command(command))
            });
        self.is_piped = outer;
        result
    }

    fn read_command(&mut self, command: &Command) -> Result<(), CommandError> {
        match command {
            Command::Simple(simple) => self.read_simple(simple),
            Command::Compound(compound, redirects) => {
                self.read_compound(compound, redirects.as_ref())
            }
            Command::Function(function) => {
                self.output.compounds.push(CompoundCommand {
                    kind: "function",
                    redirects: Redirects::default(),
                    assignments: Vec::new(),
                });
                self.read_compound(&function.body.0, function.body.1.as_ref())
            }
        }
    }

    fn read_compound(
        &mut self,
        compound: &CompoundNode,
        redirects: Option<&RedirectList>,
    ) -> Result<(), CommandError> {
        let index = self.output.compounds.len();
        self.output.compounds.push(CompoundCommand {
            kind: get_kind(compound),
            redirects: Redirects::default(),
            assignments: Vec::new(),
        });

        self.descend(|reader| reader.read_body(compound, index))?;
        for redirect in redirects.into_iter().flat_map(|list| &list.0) {
            let mut read = Redirects::default();
            self.read_redirect(redirect, &mut read)?;
            let target = &mut self.output.compounds[index].redirects;
            target.files.extend(read.files);
            target.here_texts.extend(read.here_texts);
        }
        Ok(())
    }

    fn read_body(&mut self, compound: &CompoundNode, index: usize) -> Result<(), CommandError> {
        match compound {
            CompoundNode::Arithmetic(command) => {
                self.read_expression(&command.expr.value).map(drop)
            }
            CompoundNode::ArithmeticForClause(clause) => {
                for expression in [&clause.initializer, &clause.condition, &clause.updater]
                    .into_iter()
                    .flatten()
                {
                    self.read_expression(&expression.value)?;
                }
                self.read_list(&clause.body.list)
            }
            CompoundNode::BraceGroup(group) => self.read_list(&group.list),
            CompoundNode::Subshell(subshell) => {
                self.read_in_subshell(|reader| reader.read_list(&subshell.list))
            }
            CompoundNode::ForClause(clause) => {
                self.output.compounds[index].assignments = self.read_loop_values(clause)?;
                self.read_list(&clause.body.list)
            }
            CompoundNode::CaseClause(clause) => self.read_case(clause),
            CompoundNode::IfClause(clause) => self.read_if(clause),
            CompoundNode::WhileClause(clause) | CompoundNode::UntilClause(clause) => {
                self.read_list(&clause.0)?;
                self.read_list(&clause.1.list)
            }
            CompoundNode::Coprocess(coprocess) => {
                self.read_in_subshell(|reader| reader.read_command(&coprocess.body))
            }
            CompoundNode::ExtendedTest(test) => self.read_test(&test.expr),
        }
    }

    /// Returns each value of the loop variable as an assignment.
    fn read_loop_values(
        &mut self,
        clause: &ForClauseCommand,
    ) -> Result<Vec<ShellWord>, CommandError> {
        let Some(values) = &clause.values else {
            return Ok(vec![ShellWord {
                text: format!("{}=$@", clause.variable_name),
                expansion: Expansion::Value,
            }]);
        };

        let mut assignments = Vec::new();
        for value in values {
            for word in self.read_fields(&value.value)? {
                assignments.push(ShellWord {
                    text: format!("{}={}", clause.variable_name, word.text),
                    expansion: word.expansion,
                });
            }
        }
        Ok(assignments)
    }

    fn read_case(&mut self, clause: &CaseClauseCommand) -> Result<(), CommandError> {
        self.scan_word(&clause.value)?;
        for case in &clause.cases {
            case.patterns
                .iter()
                .try_for_each(|pattern| self.scan_word(pattern))?;
            case.cmd.iter().try_for_each(|list| self.read_list(list))?;
        }
        Ok(())
    }

    fn read_if(&mut self, clause: &IfClauseCommand) -> Result<(), CommandError> {
        self.read_list(&clause.condition)?;
        self.read_list(&clause.then)?;
        for branch in clause.elses.iter().flatten() {
            branch
                .condition
                .iter()
                .try_for_each(|list| self.read_list(list))?;
            self.read_list(&branch.body)?;
        }
        Ok(())
    }

    fn read_test(&mut self, test: &ExtendedTestExpr) -> Result<(), CommandError> {
        match test {
            ExtendedTestExpr::And(left, right) | ExtendedTestExpr::Or(left, right) => {
                self.read_test(left)?;
                self.read_test(right)
            }
            ExtendedTestExpr::Not(inner) | ExtendedTestExpr::Parenthesized(inner) => {
                self.read_test(inner)
            }
            ExtendedTestExpr::UnaryTest(_, word) => self.scan_word(word),
            ExtendedTestExpr::BinaryTest(_, left, right) => {
                self.scan_word(left)?;
                self.scan_word(right)
            }
        }
    }

    /// Reads the commands in a word that is no argument.
    fn scan_word(&mut self, word: &Word) -> Result<(), CommandError> {
        self.read_word(&word.value).map(drop)
    }
}

const fn get_kind(compound: &CompoundNode) -> &'static str {
    match compound {
        CompoundNode::Arithmetic(_) => "arithmetic",
        CompoundNode::ArithmeticForClause(_) | CompoundNode::ForClause(_) => "for",
        CompoundNode::BraceGroup(_) => "group",
        CompoundNode::Subshell(_) => "subshell",
        CompoundNode::CaseClause(_) => "case",
        CompoundNode::IfClause(_) => "if",
        CompoundNode::WhileClause(_) => "while",
        CompoundNode::UntilClause(_) => "until",
        CompoundNode::Coprocess(_) => "coprocess",
        CompoundNode::ExtendedTest(_) => "test",
    }
}
