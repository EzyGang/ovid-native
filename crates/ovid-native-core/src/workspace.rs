use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, PoisonError};

use fs2::FileExt;

use crate::{
    ObservationLedger, PolicyGeneration, WorkspaceError, WorkspacePolicy, compute_sha256, path,
};

/// A shared handle to one workspace root.
///
/// Clones share one state: the closed flag, the revision, the file generations, the policy, the
/// observation ledger and the write coordinator. The revision and each file generation start at 1.
#[derive(Clone, Debug)]
pub struct Workspace {
    state: Arc<WorkspaceState>,
}

/// The exclusive write lock of one workspace.
///
/// The guard holds the in-process write coordinator and an exclusive lock on a lock file in the
/// temporary directory. The lock file name depends on the canonical root, so the lock also
/// excludes other processes that open the same root. Dropping the guard releases both locks.
///
/// The guard owns its share of the workspace state. Any thread can drop it.
#[derive(Debug)]
pub struct WorkspaceWriteGuard {
    _coordinator: WriteCoordinator,
    _file: fs::File,
}

#[derive(Debug)]
struct WorkspaceState {
    canonical_root: PathBuf,
    configured_root: PathBuf,
    state_dir: Option<PathBuf>,
    closed: AtomicBool,
    revision: AtomicU64,
    write_locked: Mutex<bool>,
    write_released: Condvar,
    observations: Mutex<ObservationLedger>,
    file_generations: Mutex<HashMap<String, u64>>,
    policy: Mutex<PolicyGeneration<WorkspacePolicy>>,
}

#[derive(Debug)]
struct WriteCoordinator {
    state: Arc<WorkspaceState>,
}

impl Workspace {
    /// Opens the workspace at the directory `value` with an optional state directory.
    ///
    /// Returns [`WorkspaceError::Configuration`] when `value` is not an existing directory.
    pub fn new(value: &str, state_dir: Option<PathBuf>) -> Result<Self, WorkspaceError> {
        let canonical_root = path::resolve_canonical_root(value)?;
        let configured_root = std::path::absolute(value).map_err(|error| {
            WorkspaceError::Configuration(format!("cannot resolve workspace root: {error}"))
        })?;
        Ok(Self::with_root(canonical_root, configured_root, state_dir))
    }

    /// Opens the workspace at a `root` that the caller already made canonical.
    #[must_use]
    pub fn from_canonical(root: &Path) -> Self {
        Self::with_root(root.to_path_buf(), root.to_path_buf(), None)
    }

    /// Returns the canonical root directory.
    #[must_use]
    pub fn root(&self) -> &Path {
        &self.state.canonical_root
    }

    /// Returns the root directory in the absolute form that opened the workspace.
    ///
    /// The form can differ from [`Workspace::root`] when the root path contains a symbolic link.
    #[must_use]
    pub fn configured_root(&self) -> &Path {
        &self.state.configured_root
    }

    /// Returns the state directory, when the workspace has one.
    #[must_use]
    pub fn state_dir(&self) -> Option<&Path> {
        self.state.state_dir.as_deref()
    }

    /// Returns [`WorkspaceError::Closed`] after [`Workspace::close`].
    pub fn ensure_open(&self) -> Result<(), WorkspaceError> {
        if self.state.closed.load(Ordering::Acquire) {
            return Err(WorkspaceError::Closed);
        }

        Ok(())
    }

    /// Closes the workspace for every clone. Later operations return [`WorkspaceError::Closed`].
    pub fn close(&self) {
        self.state.closed.store(true, Ordering::Release);
    }

    /// Returns `true` after [`Workspace::close`].
    #[must_use]
    pub fn is_closed(&self) -> bool {
        self.state.closed.load(Ordering::Acquire)
    }

    /// Returns the current workspace revision.
    #[must_use]
    pub fn revision(&self) -> u64 {
        self.state.revision.load(Ordering::Acquire)
    }

    /// Increases the workspace revision by one and returns the new revision.
    pub fn mark_changed(&self) -> u64 {
        self.state.revision.fetch_add(1, Ordering::AcqRel) + 1
    }

    /// Acquires the exclusive write lock of the workspace.
    ///
    /// The call blocks until no other thread or process holds the lock. Returns
    /// [`WorkspaceError::Closed`] for a closed workspace and [`WorkspaceError::Write`] when the
    /// lock file fails.
    pub fn acquire_write_guard(&self) -> Result<WorkspaceWriteGuard, WorkspaceError> {
        self.ensure_open()?;
        let locked = self.lock(&self.state.write_locked)?;
        let mut locked = self
            .state
            .write_released
            .wait_while(locked, |locked| *locked)
            .map_err(|_| {
                WorkspaceError::Configuration("workspace state lock is unavailable".to_owned())
            })?;
        *locked = true;
        drop(locked);
        let coordinator = WriteCoordinator {
            state: Arc::clone(&self.state),
        };
        let name = format!(
            "ovid-native-workspace-{}.lock",
            compute_sha256(self.root().to_string_lossy().as_bytes())
        );
        let file = OpenOptions::new()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(std::env::temp_dir().join(name))
            .map_err(|error| {
                WorkspaceError::Write(format!("cannot open workspace lock: {error}"))
            })?;
        FileExt::lock_exclusive(&file)
            .map_err(|error| WorkspaceError::Write(format!("cannot lock workspace: {error}")))?;

        Ok(WorkspaceWriteGuard {
            _coordinator: coordinator,
            _file: file,
        })
    }

    /// Locks and returns the observation ledger of the workspace.
    ///
    /// Release the guard before a call that locks the ledger again.
    pub fn lock_observations(&self) -> Result<MutexGuard<'_, ObservationLedger>, WorkspaceError> {
        self.ensure_open()?;
        self.lock(&self.state.observations)
    }

    /// Returns the generation of the normalized workspace-relative `path`.
    pub fn get_file_generation(&self, path: &str) -> Result<u64, WorkspaceError> {
        let mut generations = self.lock(&self.state.file_generations)?;
        Ok(*generations.entry(path.to_owned()).or_insert(1))
    }

    /// Records a change of `path` and returns its new generation and the new workspace revision.
    ///
    /// Call it under [`Workspace::acquire_write_guard`] after each write of a workspace file.
    pub fn mark_file_changed(&self, path: &str) -> Result<(u64, u64), WorkspaceError> {
        let mut generations = self.lock(&self.state.file_generations)?;
        let generation = generations.entry(path.to_owned()).or_insert(1);
        *generation = generation.saturating_add(1);
        Ok((*generation, self.mark_changed()))
    }

    /// Returns the current workspace policy and its generation.
    pub fn get_policy(&self) -> Result<PolicyGeneration<WorkspacePolicy>, WorkspaceError> {
        self.ensure_open()?;
        Ok(self.lock(&self.state.policy)?.clone())
    }

    /// Replaces the workspace policy under the write lock and returns the result.
    ///
    /// The generation increases only when the policy value changes.
    pub fn set_policy(
        &self,
        policy: WorkspacePolicy,
    ) -> Result<PolicyGeneration<WorkspacePolicy>, WorkspaceError> {
        let _coordinator = self.acquire_write_guard()?;

        self.ensure_open()?;
        let mut current = self.lock(&self.state.policy)?;
        current.replace(policy);
        Ok(current.clone())
    }

    fn with_root(
        canonical_root: PathBuf,
        configured_root: PathBuf,
        state_dir: Option<PathBuf>,
    ) -> Self {
        Self {
            state: Arc::new(WorkspaceState {
                canonical_root,
                configured_root,
                state_dir,
                closed: AtomicBool::new(false),
                revision: AtomicU64::new(1),
                write_locked: Mutex::new(false),
                write_released: Condvar::new(),
                observations: Mutex::new(ObservationLedger::default()),
                file_generations: Mutex::new(HashMap::new()),
                policy: Mutex::new(PolicyGeneration {
                    policy: WorkspacePolicy::default(),
                    generation: 1,
                }),
            }),
        }
    }

    fn lock<'a, T>(&self, mutex: &'a Mutex<T>) -> Result<MutexGuard<'a, T>, WorkspaceError> {
        mutex.lock().map_err(|_| {
            WorkspaceError::Configuration("workspace state lock is unavailable".to_owned())
        })
    }
}

impl Drop for WriteCoordinator {
    fn drop(&mut self) {
        let mut locked = self
            .state
            .write_locked
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        *locked = false;
        drop(locked);
        self.state.write_released.notify_one();
    }
}
