use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use fff_search::{
    FFFMode, FilePicker, FilePickerOptions, GitRecencyConfig, SharedFilePicker, SharedFrecency,
};
use ovid_native_core::Workspace;
use pyo3::prelude::*;

use crate::fff::FffError;
use crate::fff::types::{FffConfig, FffLimits, NativeFffIndexStatus};

#[derive(Debug)]
pub(crate) struct FffEngineState {
    pub workspace: Workspace,
    pub picker: SharedFilePicker,
    pub frecency: SharedFrecency,
    pub config: FffConfig,
    pub limits: FffLimits,
    started: AtomicBool,
    closed: AtomicBool,
    startup_lock: Mutex<()>,
}

#[pyclass(frozen)]
#[derive(Clone, Debug)]
pub(crate) struct NativeFffEngine {
    pub(crate) inner: Arc<FffEngineState>,
}

impl NativeFffEngine {
    pub(crate) fn new(
        workspace: Workspace,
        config: FffConfig,
        limits: FffLimits,
    ) -> Result<Self, FffError> {
        validate_config(&config, &limits)?;
        workspace.ensure_open()?;
        Ok(Self {
            inner: Arc::new(FffEngineState {
                workspace,
                picker: SharedFilePicker::default(),
                frecency: SharedFrecency::default(),
                config,
                limits,
                started: AtomicBool::new(false),
                closed: AtomicBool::new(false),
                startup_lock: Mutex::new(()),
            }),
        })
    }
}

impl FffEngineState {
    pub(crate) fn start(&self) -> Result<NativeFffIndexStatus, FffError> {
        let _startup_guard = self
            .startup_lock
            .lock()
            .map_err(|_| FffError::Startup("FFF startup lock is poisoned".to_owned()))?;
        self.ensure_open()?;

        if !self.started.load(Ordering::Acquire) {
            let options = FilePickerOptions {
                base_path: self.workspace.root().to_string_lossy().into_owned(),
                enable_mmap_cache: self.config.enable_mmap_cache,
                enable_content_indexing: self.config.enable_content_indexing,
                mode: FFFMode::Ai,
                cache_budget: None,
                watch: self.config.watch,
                follow_symlinks: false,
                enable_fs_root_scanning: false,
                enable_home_dir_scanning: false,
                git_recency: GitRecencyConfig {
                    enabled: false,
                    ..GitRecencyConfig::default()
                },
            };
            FilePicker::new_with_shared_state(self.picker.clone(), self.frecency.clone(), options)
                .map_err(|error| FffError::Startup(error.to_string()))?;
            self.started.store(true, Ordering::Release);
        }

        self.get_status()
    }

    pub(crate) fn wait_ready(
        &self,
        timeout_seconds: f64,
    ) -> Result<NativeFffIndexStatus, FffError> {
        self.start()?;
        let timeout = Duration::from_secs_f64(timeout_seconds);

        if !self.picker.wait_for_indexing_complete(timeout) {
            return Err(FffError::IndexNotReady);
        }
        if self.config.watch && !self.picker.wait_for_watcher(timeout) {
            return Err(FffError::IndexNotReady);
        }

        self.get_status()
    }

    pub(crate) fn get_status(&self) -> Result<NativeFffIndexStatus, FffError> {
        self.ensure_open()?;
        if !self.started.load(Ordering::Acquire) {
            return Ok((
                "new".to_owned(),
                0,
                false,
                self.config.watch,
                self.config.enable_content_indexing,
            ));
        }

        let progress = self.run_with_picker(|picker| Ok(picker.get_scan_progress()))?;
        let complete = !progress.is_scanning && progress.is_warmup_complete;
        let state = if complete { "ready" } else { "indexing" };

        Ok((
            state.to_owned(),
            progress.scanned_files_count,
            complete,
            self.config.watch,
            self.config.enable_content_indexing,
        ))
    }

    pub(crate) fn run_with_picker<T, F>(&self, operation: F) -> Result<T, FffError>
    where
        F: FnOnce(&FilePicker) -> Result<T, FffError>,
    {
        let guard = self
            .picker
            .read()
            .map_err(|error| FffError::Runtime(error.to_string()))?;
        let picker = guard
            .as_ref()
            .ok_or_else(|| FffError::Runtime("FFF picker is unavailable".to_owned()))?;
        operation(picker)
    }

    /// Removes the watcher-added entries whose file is gone, then runs `operation` under the same write lock.
    ///
    /// Thus a search lists no watcher-added file that is gone when the search starts.
    pub(crate) fn run_with_current_picker<T, F>(&self, operation: F) -> Result<T, FffError>
    where
        F: FnOnce(&FilePicker) -> Result<T, FffError>,
    {
        let mut guard = self
            .picker
            .write()
            .map_err(|error| FffError::Runtime(error.to_string()))?;
        let picker = guard
            .as_mut()
            .ok_or_else(|| FffError::Runtime("FFF picker is unavailable".to_owned()))?;
        let base = picker.base_path().to_path_buf();
        let gone: Vec<_> = picker
            .get_overflow_files()
            .iter()
            .filter(|file| !file.is_deleted())
            .map(|file| base.join(file.relative_path(&*picker)))
            .filter(|path| {
                std::fs::symlink_metadata(path)
                    .is_err_and(|error| error.kind() == std::io::ErrorKind::NotFound)
            })
            .collect();
        for path in gone {
            picker.remove_file_by_path(path);
        }
        operation(picker)
    }

    pub(crate) fn rescan(&self) -> Result<NativeFffIndexStatus, FffError> {
        self.ensure_started()?;
        self.picker
            .trigger_full_rescan_async(&self.frecency)
            .map_err(|error| FffError::Runtime(error.to_string()))?;
        self.get_status()
    }

    pub(crate) fn close(&self) -> Result<(), FffError> {
        let _startup_guard = self
            .startup_lock
            .lock()
            .map_err(|_| FffError::Startup("FFF startup lock is poisoned".to_owned()))?;
        if self.closed.swap(true, Ordering::AcqRel) {
            return Ok(());
        }

        self.picker.cancel();
        self.picker.shutdown_watches_and_wait();
        let mut guard = self
            .picker
            .write()
            .map_err(|error| FffError::Runtime(error.to_string()))?;
        if let Some(picker) = guard.as_mut() {
            picker.stop_background_monitor();
        }
        guard.take();

        Ok(())
    }

    pub(crate) fn ensure_started(&self) -> Result<(), FffError> {
        self.ensure_open()?;
        self.start()?;
        let status = self.wait_ready(self.config.initial_scan_timeout_seconds)?;
        if status.0 != "ready" {
            return Err(FffError::IndexNotReady);
        }

        Ok(())
    }

    pub(crate) fn ensure_open(&self) -> Result<(), FffError> {
        self.workspace.ensure_open()?;
        if self.closed.load(Ordering::Acquire) {
            return Err(FffError::Closed);
        }

        Ok(())
    }
}

impl Drop for FffEngineState {
    fn drop(&mut self) {
        let _ = self.close();
    }
}

fn validate_config(config: &FffConfig, limits: &FffLimits) -> Result<(), FffError> {
    let positive = config.initial_scan_timeout_seconds.is_finite()
        && config.initial_scan_timeout_seconds > 0.0
        && config.search_timeout_seconds.is_finite()
        && config.search_timeout_seconds > 0.0
        && limits.max_search_timeout_seconds.is_finite()
        && limits.max_search_timeout_seconds > 0.0;
    if !positive {
        return Err(FffError::Configuration(
            "FFF timeouts must be finite and positive".to_owned(),
        ));
    }

    Ok(())
}
