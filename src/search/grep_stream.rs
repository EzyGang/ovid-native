use std::{
    collections::BTreeMap,
    num::NonZero,
    ops::ControlFlow,
    panic,
    sync::{
        Condvar, Mutex, PoisonError,
        atomic::{AtomicBool, Ordering},
        mpsc::{self, Receiver, Sender},
    },
    thread,
};

use ovid_native_core::{ScanSummary, WorkCompletion, WorkControl, WorkspaceEntry};

use crate::search::{
    SearchError,
    grep::SearchPage,
    grep_file::{Outcome, search_entry},
    grep_matcher::{CompiledMatcher, build_searcher},
    types::GrepRequest,
};

/// Searches the entries that `walk` sends and applies the outcomes to one page in walk order.
///
/// `walk` runs on its own thread and sends entries through a bounded channel. Workers take small
/// groups of entries and search them in parallel inside a bounded window of entries. When the page
/// stops, the walk and the workers stop.
pub(crate) fn search_stream<W>(
    walk: W,
    request: &GrepRequest,
    matcher: &CompiledMatcher,
    control: &WorkControl,
) -> Result<(SearchPage, WorkCompletion), SearchError>
where
    W: FnOnce(
            &mut dyn FnMut(WorkspaceEntry) -> ControlFlow<()>,
        ) -> Result<ControlFlow<(), ScanSummary>, ovid_native_core::WorkspaceError>
        + Send,
{
    let workers = thread::available_parallelism()
        .map_or(1, NonZero::get)
        .min(12);
    let window = workers * 4 * CANDIDATE_GROUP;
    let (candidates, receiver) = mpsc::sync_channel(window);
    let (outcomes, results) = mpsc::channel();
    let queue = &Queue::new(receiver, window);

    thread::scope(|scope| {
        let walker = scope.spawn(move || {
            walk(&mut |entry| {
                if queue.is_halted() || candidates.send(entry).is_err() {
                    return ControlFlow::Break(());
                }
                ControlFlow::Continue(())
            })
        });
        for _ in 0..workers {
            let (matcher, outcomes) = (matcher.clone(), outcomes.clone());
            scope.spawn(move || search_worker(queue, &matcher, &outcomes, request, control));
        }
        drop(outcomes);
        let _halt = HaltOnPanic { queue };
        let collected = collect_in_order(results, queue, request);
        queue.halt();
        let walked = walker
            .join()
            .unwrap_or_else(|payload| panic::resume_unwind(payload));
        let (page, stopped) = collected?;
        let completion = match stopped {
            Some(completion) => completion,
            None => walked?
                .continue_value()
                .map_or(WorkCompletion::Complete, |summary| summary.completion),
        };
        Ok((page, completion))
    })
}

const CANDIDATE_GROUP: usize = 16;

struct Queue {
    taker: Mutex<Taker>,
    emitted: Mutex<usize>,
    advanced: Condvar,
    halted: AtomicBool,
    window: usize,
}

struct Taker {
    receiver: Receiver<WorkspaceEntry>,
    next: usize,
}

/// Halts the search when the owning thread panics, so that no other thread waits for it.
struct HaltOnPanic<'q> {
    queue: &'q Queue,
}

fn search_worker(
    queue: &Queue,
    matcher: &CompiledMatcher,
    outcomes: &Sender<(usize, Vec<Outcome>)>,
    request: &GrepRequest,
    control: &WorkControl,
) {
    let _halt = HaltOnPanic { queue };
    let mut searcher = build_searcher(request);
    while let Some((start, group)) = queue.take() {
        let searched = group
            .iter()
            .map_while(|entry| {
                (!queue.is_halted())
                    .then(|| search_entry(entry, request, matcher, &mut searcher, control))
            })
            .collect();
        if outcomes.send((start, searched)).is_err() {
            return;
        }
    }
}

fn collect_in_order(
    results: Receiver<(usize, Vec<Outcome>)>,
    queue: &Queue,
    request: &GrepRequest,
) -> Result<(SearchPage, Option<WorkCompletion>), SearchError> {
    let mut page = SearchPage::default();
    let mut pending = BTreeMap::new();
    let mut next = 0;
    for (start, outcomes) in results {
        if outcomes
            .iter()
            .any(|outcome| matches!(outcome, Outcome::Failed(SearchError::Cancelled)))
        {
            return Err(SearchError::Cancelled);
        }
        pending.insert(start, outcomes);
        while let Some(outcomes) = pending.remove(&next) {
            next += outcomes.len();
            for outcome in outcomes {
                if let Some(completion) = page.apply(outcome, request)? {
                    return Ok((page, Some(completion)));
                }
            }
            queue.advance(next);
        }
    }

    Ok((page, None))
}

impl Queue {
    fn new(receiver: Receiver<WorkspaceEntry>, window: usize) -> Self {
        Self {
            taker: Mutex::new(Taker { receiver, next: 0 }),
            emitted: Mutex::new(0),
            advanced: Condvar::new(),
            halted: AtomicBool::new(false),
            window,
        }
    }

    fn take(&self) -> Option<(usize, Vec<WorkspaceEntry>)> {
        let mut taker = self.taker.lock().unwrap_or_else(PoisonError::into_inner);
        let room = self.compute_room(taker.next)?;
        let mut group = vec![taker.receiver.recv().ok()?];
        while group.len() < room.min(CANDIDATE_GROUP) {
            match taker.receiver.try_recv() {
                Ok(entry) => group.push(entry),
                Err(_) => break,
            }
        }
        let start = taker.next;
        taker.next += group.len();
        Some((start, group))
    }

    fn compute_room(&self, next: usize) -> Option<usize> {
        let mut emitted = self.emitted.lock().unwrap_or_else(PoisonError::into_inner);
        loop {
            if self.is_halted() {
                return None;
            }
            let room = (*emitted + self.window).saturating_sub(next);
            if room > 0 {
                return Some(room);
            }
            emitted = self
                .advanced
                .wait(emitted)
                .unwrap_or_else(PoisonError::into_inner);
        }
    }

    fn advance(&self, emitted: usize) {
        *self.emitted.lock().unwrap_or_else(PoisonError::into_inner) = emitted;
        self.advanced.notify_all();
    }

    fn is_halted(&self) -> bool {
        self.halted.load(Ordering::Relaxed)
    }

    /// Stops the workers and the walk, and drops the entries that the walk still sends.
    fn halt(&self) {
        let emitted = self.emitted.lock().unwrap_or_else(PoisonError::into_inner);
        self.halted.store(true, Ordering::Relaxed);
        drop(emitted);
        self.advanced.notify_all();
        let taker = self.taker.lock().unwrap_or_else(PoisonError::into_inner);
        while taker.receiver.recv().is_ok() {}
    }
}

impl Drop for HaltOnPanic<'_> {
    fn drop(&mut self) {
        if thread::panicking() {
            self.queue.halt();
        }
    }
}
