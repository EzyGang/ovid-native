use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

/// A cancellation flag that all clones share.
///
/// A new flag is not cancelled. After [`Cancellation::cancel`], every clone reports the
/// cancellation.
#[derive(Clone, Debug, Default)]
pub struct Cancellation {
    cancelled: Arc<AtomicBool>,
}

/// The reason that a [`WorkControl`] check stops work.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum WorkStopped {
    /// The shared [`Cancellation`] is cancelled.
    Cancelled,
    /// The deadline is reached.
    Deadline,
}

/// Cooperative cancellation and an optional deadline for one operation.
#[derive(Clone, Debug)]
pub struct WorkControl {
    deadline: Option<Instant>,
    cancellation: Cancellation,
}

impl Cancellation {
    /// Returns a flag that is not cancelled.
    #[must_use]
    pub fn new() -> Self {
        Self {
            cancelled: Arc::new(AtomicBool::new(false)),
        }
    }

    /// Cancels the flag for every clone.
    pub fn cancel(&self) {
        self.cancelled.store(true, Ordering::Relaxed);
    }

    /// Returns `true` after a clone calls [`Cancellation::cancel`].
    #[must_use]
    pub fn is_cancelled(&self) -> bool {
        self.cancelled.load(Ordering::Relaxed)
    }

    /// Returns the flag that all clones share, for a library that polls an [`AtomicBool`].
    #[must_use]
    pub fn share_flag(&self) -> Arc<AtomicBool> {
        Arc::clone(&self.cancelled)
    }
}

impl WorkControl {
    /// Returns a control that stops at `cancellation` or after `timeout`.
    ///
    /// A `None` timeout, or a timeout that the clock cannot add, sets no deadline.
    #[must_use]
    pub fn new(cancellation: Cancellation, timeout: Option<Duration>) -> Self {
        Self {
            deadline: timeout.and_then(|duration| Instant::now().checked_add(duration)),
            cancellation,
        }
    }

    /// Checks the cancellation first, then the deadline.
    pub fn check_stopped(&self) -> Result<(), WorkStopped> {
        self.check_cancellation()?;
        self.check_deadline()
    }

    /// Checks the cancellation at each call and the deadline once in each `interval` iterations.
    ///
    /// The deadline check runs when `iteration` is a multiple of `interval`.
    pub fn check_stopped_periodically(
        &self,
        iteration: usize,
        interval: usize,
    ) -> Result<(), WorkStopped> {
        self.check_cancellation()?;

        if iteration.is_multiple_of(interval) {
            self.check_deadline()?;
        }

        Ok(())
    }

    fn check_cancellation(&self) -> Result<(), WorkStopped> {
        if self.cancellation.is_cancelled() {
            return Err(WorkStopped::Cancelled);
        }

        Ok(())
    }

    fn check_deadline(&self) -> Result<(), WorkStopped> {
        if self
            .deadline
            .is_some_and(|deadline| Instant::now() >= deadline)
        {
            return Err(WorkStopped::Deadline);
        }

        Ok(())
    }
}
