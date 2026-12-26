use std::io::PipeWriter;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use brush_builtins::{BuiltinSet, default_builtins};
use brush_core::{
    ExecutionParameters, ProfileLoadBehavior, RcLoadBehavior, Shell, ShellValue, ShellVariable,
    extensions::{DefaultErrorFormatter, ShellExtensionsImpl},
    openfiles::{OpenFile, OpenFiles},
};
use ovid_native_process::ProcessScope;

use crate::command::CommandError;
use crate::command::launcher::ScopedLauncher;

pub(super) type CommandShell = Shell<ShellExtensionsImpl<DefaultErrorFormatter, ScopedLauncher>>;

/// Builds the shell without the environment of a request. It decides the options of the parser.
pub(super) async fn build_shell(
    cwd: PathBuf,
    scope: Arc<ProcessScope>,
) -> Result<CommandShell, CommandError> {
    Shell::builder_with_extensions()
        .do_not_inherit_env(true)
        .profile(ProfileLoadBehavior::Skip)
        .rc(RcLoadBehavior::Skip)
        .builtins(default_builtins(BuiltinSet::BashMode))
        .process_launcher(ScopedLauncher { scope })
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
) -> Result<CommandShell, CommandError> {
    let mut shell = build_shell(cwd.to_path_buf(), scope).await?;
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

pub(super) fn build_execution_parameters(
    shell: &CommandShell,
    stdin: OpenFile,
    stdout: PipeWriter,
    stderr: PipeWriter,
) -> ExecutionParameters {
    let mut params = shell.default_exec_params();
    params.set_fd(OpenFiles::STDIN_FD, stdin);
    params.set_fd(OpenFiles::STDOUT_FD, OpenFile::from(stdout));
    params.set_fd(OpenFiles::STDERR_FD, OpenFile::from(stderr));
    params
}
