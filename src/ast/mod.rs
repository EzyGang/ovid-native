mod language;
mod matches;
pub(crate) mod python;
mod rewrite;
mod search;
mod source;
#[cfg(test)]
mod tests;
mod types;

#[derive(Debug)]
pub enum AstError {
    Configuration(String),
    Path(String),
    Language(String),
    Pattern(String),
    Limit(String),
    Stale(String),
    Write(String),
    Cancelled,
}

impl From<crate::workspace::WorkspaceError> for AstError {
    fn from(error: crate::workspace::WorkspaceError) -> Self {
        use crate::workspace::WorkspaceError as E;

        match error {
            E::Configuration(message) => Self::Configuration(message),
            E::Path(message) | E::Read(message) | E::Encoding(message) | E::Binary(message) => {
                Self::Path(message)
            }
            E::Limit(message) => Self::Limit(message),
            E::EditMode(message) | E::Patch(message) => Self::Pattern(message),
            E::PartialCommit { .. } | E::Write(_) => Self::Write(error.into_message()),
            E::Cancelled => Self::Cancelled,
            E::Deadline => Self::Limit("workspace operation reached its deadline".to_owned()),
            other => Self::Stale(other.into_message()),
        }
    }
}

impl From<ovid_native_core::WorkspaceError> for AstError {
    fn from(error: ovid_native_core::WorkspaceError) -> Self {
        crate::workspace::WorkspaceError::from(error).into()
    }
}
