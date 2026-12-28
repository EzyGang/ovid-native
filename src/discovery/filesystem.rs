use std::fs::{self, File};
use std::io::{self, ErrorKind, Read};
use std::path::{Path, PathBuf};

use ovid_native_core::{WorkControl, WorkStopped};

use crate::discovery::types::{DiscoveryError, MAX_TEXT_FILES, TextFileBatch, validate_entry_name};

pub(crate) fn find_ancestor_entry(
    start: &Path,
    name: &str,
) -> Result<Option<PathBuf>, DiscoveryError> {
    validate_entry_name(name)?;
    let mut current = resolve_absolute_directory(start, "discovery start")?;

    loop {
        match fs::symlink_metadata(current.join(name)) {
            Ok(_) => return Ok(Some(current)),
            Err(error) if error.kind() == ErrorKind::NotFound => (),
            Err(error) => {
                return Err(DiscoveryError::Read(format!(
                    "could not inspect ancestor entry {name}: {error}"
                )));
            }
        }
        if !current.pop() {
            return Ok(None);
        }
    }
}

pub(crate) fn read_text_files(
    paths: Vec<String>,
    max_bytes: u64,
    control: &WorkControl,
) -> Result<TextFileBatch, DiscoveryError> {
    if paths.len() > MAX_TEXT_FILES {
        return Err(DiscoveryError::Configuration(format!(
            "text file batch must contain at most {MAX_TEXT_FILES} paths"
        )));
    }

    let mut batch = TextFileBatch::default();
    for path in paths {
        control.check_stopped().map_err(convert_stopped_to_error)?;
        match read_text_file(&path, max_bytes) {
            Ok(content) => batch.files.push((path, content)),
            Err(error) if error.kind() == ErrorKind::NotFound => (),
            Err(error) => batch.skipped.push((path, error.to_string())),
        }
    }

    Ok(batch)
}

fn read_text_file(path: &str, max_bytes: u64) -> io::Result<String> {
    // The open of a named pipe without a writer never returns.
    if !fs::metadata(path)?.is_file() {
        return Err(io::Error::other("not a regular file"));
    }

    let mut bytes = Vec::new();
    File::open(path)?
        .take(max_bytes.saturating_add(1))
        .read_to_end(&mut bytes)?;
    if bytes.len() as u64 > max_bytes {
        return Err(io::Error::other(format!("larger than {max_bytes} bytes")));
    }

    let content = String::from_utf8(bytes).map_err(|_| io::Error::other("not valid UTF-8 text"))?;
    if content.contains('\r') {
        return Ok(content.replace("\r\n", "\n").replace('\r', "\n"));
    }

    Ok(content)
}

fn convert_stopped_to_error(stopped: WorkStopped) -> DiscoveryError {
    match stopped {
        WorkStopped::Cancelled => DiscoveryError::Cancelled,
        WorkStopped::Deadline => {
            DiscoveryError::Read("text file read reached its deadline".to_owned())
        }
    }
}

fn resolve_absolute_directory(path: &Path, label: &str) -> Result<PathBuf, DiscoveryError> {
    let absolute = if path.is_absolute() {
        path.to_path_buf()
    } else {
        std::env::current_dir()
            .map_err(|error| {
                DiscoveryError::Path(format!("cannot resolve current directory: {error}"))
            })?
            .join(path)
    };
    if !fs::metadata(&absolute).is_ok_and(|metadata| metadata.is_dir()) {
        return Err(DiscoveryError::Path(format!("{label} must be a directory")));
    }

    Ok(absolute)
}
