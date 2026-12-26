use std::io::PipeWriter;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use brush_builtins::{BuiltinSet, default_builtins};
use brush_core::{
    ExecutionResult, ProfileLoadBehavior, RcLoadBehavior, Shell, ShellValue, ShellVariable,
    SourceInfo,
    extensions::{DefaultErrorFormatter, ShellExtensionsImpl},
    openfiles::{OpenFile, OpenFiles},
};
use ovid_native_process::ProcessScope;

use crate::command::launcher::ScopedLauncher;
use crate::command::spawner::{ScopedSpawner, run_until_stopped};
use crate::command::{CommandCancellation, CommandError};

pub(super) type CommandShell =
    Shell<ShellExtensionsImpl<DefaultErrorFormatter, ScopedLauncher, ScopedSpawner>>;

/// The environment and the files that one shell starts with.
pub(super) struct ShellRun {
    pub source: &'static str,
    pub cwd: PathBuf,
    pub env: Vec<(String, String)>,
    pub env_remove: Vec<String>,
    pub stdin: OpenFile,
    pub stdout: PipeWriter,
    pub stderr: PipeWriter,
}

/// Runs `command` in a new shell and returns `None` after `stop`.
///
/// The tasks that the command leaves in the background run until `stop`. Call it on a thread that
/// the shell can block.
pub(super) async fn run_shell(
    run: ShellRun,
    command: String,
    scope: Arc<ProcessScope>,
    stop: CommandCancellation,
) -> Option<Result<ExecutionResult, CommandError>> {
    run_until_stopped(&stop, async {
        let mut shell =
            create_shell(&run.cwd, &run.env, &run.env_remove, scope, stop.clone()).await?;
        let mut params = shell.default_exec_params();
        params.set_fd(OpenFiles::STDIN_FD, run.stdin);
        params.set_fd(OpenFiles::STDOUT_FD, run.stdout.into());
        params.set_fd(OpenFiles::STDERR_FD, run.stderr.into());
        shell
            .run_string(command, &SourceInfo::from(run.source), &params)
            .await
            .map_err(|error| CommandError::Execution(error.to_string()))
    })
    .await
}

/// Builds the shell without the environment of a request. It decides the options of the parser.
pub(super) async fn build_shell(
    cwd: PathBuf,
    scope: Arc<ProcessScope>,
    stop: CommandCancellation,
) -> Result<CommandShell, CommandError> {
    Shell::builder_with_extensions()
        .do_not_inherit_env(true)
        .profile(ProfileLoadBehavior::Skip)
        .rc(RcLoadBehavior::Skip)
        .builtins(default_builtins(BuiltinSet::BashMode))
        .process_launcher(ScopedLauncher {
            scope,
            stop: stop.clone(),
        })
        .task_spawner(ScopedSpawner { stop })
        .working_dir(cwd)
        .build()
        .await
        .map_err(|error| CommandError::Execution(error.to_string()))
}

pub(super) async fn create_shell(
    cwd: &Path,
    env: &[(String, String)],
    env_remove: &[String],
    scope: Arc<ProcessScope>,
    stop: CommandCancellation,
) -> Result<CommandShell, CommandError> {
    let mut shell = build_shell(cwd.to_path_buf(), scope, stop).await?;
    for name in ["exec", "suspend"] {
        if let Some(builtin) = shell.builtins_mut().get_mut(name) {
            builtin.set_enabled(false);
        }
    }
    // Windows treats environment names case-insensitively, so a removal must match any case.
    let is_removed = |name: &str| {
        env_remove.iter().any(|removed| {
            if cfg!(windows) {
                removed.eq_ignore_ascii_case(name)
            } else {
                removed == name
            }
        })
    };
    let inherited = std::env::vars().filter(|(name, _)| !is_removed(name));
    for (name, value) in inherited.chain(env.iter().cloned()) {
        let mut variable = ShellVariable::new(ShellValue::String(value));
        variable.export();
        shell
            .env_mut()
            .set_global(name, variable)
            .map_err(|error| CommandError::Execution(error.to_string()))?;
    }
    shell
        .set_working_dir(cwd)
        .map_err(|error| CommandError::Execution(error.to_string()))?;
    Ok(shell)
}
