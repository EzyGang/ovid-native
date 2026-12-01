use std::path::PathBuf;
use std::time::SystemTime;

/// The entry kinds that a scan returns.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ScanFileKind {
    /// Regular files only.
    Files,
    /// Directories only.
    Directories,
    /// Regular files and directories.
    FilesAndDirectories,
}

/// The metadata that a scan reads for each entry.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum MetadataLevel {
    /// No size and no modification time.
    Minimal,
    /// The size of each file.
    Size,
    /// The size of each file and the modification time of each entry.
    Full,
}

/// The order of the scan result.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ScanOrder {
    /// Sorted by relative path.
    Path,
    /// The order of the directory walk.
    Unordered,
}

/// The kind of one scanned entry.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum WorkspaceFileType {
    /// A regular file, or a symbolic link to a regular file.
    File,
    /// A directory.
    Directory,
}

/// The reason that an operation stopped.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum WorkCompletion {
    /// The operation examined every selected entry.
    Complete,
    /// The operation reached its entry limit.
    FileLimitReached,
    /// The operation reached its deadline.
    DeadlineReached,
}

/// The selections, filters and limits of one workspace scan.
#[derive(Clone, Debug)]
pub struct ScanRequest {
    /// Workspace-relative paths, directories or glob patterns. `.` selects the whole workspace.
    pub selections: Vec<String>,
    /// Include entries whose names start with a dot.
    pub include_hidden: bool,
    /// Apply `.gitignore` and `.ignore` files.
    pub respect_gitignore: bool,
    /// Directory names to skip, unless a selection names them.
    pub exclude_directories: Vec<String>,
    /// The entry kinds to return.
    pub file_kind: ScanFileKind,
    /// The metadata to read.
    pub metadata: MetadataLevel,
    /// The order of the result.
    pub order: ScanOrder,
    /// The maximum number of entries to return.
    pub max_files: usize,
}

/// One entry that a scan returns.
#[derive(Clone, Debug)]
pub struct WorkspaceEntry {
    /// The full path of the entry. It starts with the workspace root.
    pub path: PathBuf,
    /// The workspace-relative path with `/` separators.
    pub relative: String,
    /// The kind of the entry.
    pub file_type: WorkspaceFileType,
    /// The file size, when the metadata level reads it.
    pub size: Option<u64>,
    /// The modification time, when the metadata level reads it.
    pub modified: Option<SystemTime>,
}

/// The result of one workspace scan.
#[derive(Clone, Debug)]
pub struct ScanResult {
    /// The selected entries.
    pub entries: Vec<WorkspaceEntry>,
    /// The number of selected entries that the scan examined.
    pub scanned_entries: usize,
    /// The number of walked entries that the scan did not select or that repeat an entry.
    pub skipped_entries: usize,
    /// The reason that the scan stopped.
    pub completion: WorkCompletion,
}

/// The counts and the completion of one walk of [`crate::Workspace::scan_each`].
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct ScanSummary {
    /// The number of selected entries that the walk examined.
    pub scanned_entries: usize,
    /// The number of walked entries that the walk did not select or that repeat an entry.
    pub skipped_entries: usize,
    /// The reason that the walk stopped.
    pub completion: WorkCompletion,
}
