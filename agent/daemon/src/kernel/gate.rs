//! Admission to what the machine has one of. One generation at a time: a request a person is waiting on goes ahead of a
//! task's, and a task that has waited long enough goes next, so neither side can starve. Nothing running is preempted:
//! the model server has no way to pause a generation.

use crate::worker::CancelToken;
use serde_json::{json, Value};
use std::sync::{Arc, Mutex, PoisonError};
use std::time::{Duration, Instant};
use tokio::sync::Notify;

/// A task's generation that has waited this long goes ahead of new interactive ones.
const AGED: Duration = Duration::from_secs(20);

#[derive(Default)]
struct Held {
    busy: bool,
    interactive: u32,
    background: Vec<Instant>,
    granted: u64,
    waited_ms_max: u64,
    queue_max: u32,
}

#[derive(Default)]
pub struct Gate {
    held: Mutex<Held>,
    freed: Notify,
}

pub struct Permit(Arc<Gate>);

impl Drop for Permit {
    fn drop(&mut self) {
        self.0.lock().busy = false;
        self.0.freed.notify_waiters();
    }
}

/// Takes a waiter off the queue however its wait ends.
struct Waiting<'a>(&'a Gate, bool, Instant);

impl Drop for Waiting<'_> {
    fn drop(&mut self) {
        let mut h = self.0.lock();
        if self.1 {
            if let Some(i) = h.background.iter().position(|t| *t == self.2) {
                h.background.remove(i);
            }
        } else {
            h.interactive -= 1;
        }
        drop(h);
        self.0.freed.notify_waiters();
    }
}

impl Gate {
    fn lock(&self) -> std::sync::MutexGuard<'_, Held> {
        self.held.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// `None` when cancelled while waiting.
    pub async fn acquire(
        self: &Arc<Self>,
        background: bool,
        cancel: &CancelToken,
    ) -> Option<Permit> {
        let since = Instant::now();
        {
            let mut h = self.lock();
            if background {
                h.background.push(since);
            } else {
                h.interactive += 1;
            }
            let n = h.interactive + h.background.len() as u32;
            h.queue_max = h.queue_max.max(n);
        }
        let _waiting = Waiting(self, background, since);
        loop {
            if cancel.is_cancelled() {
                return None;
            }
            let freed = self.freed.notified();
            tokio::pin!(freed);
            freed.as_mut().enable();
            {
                let mut h = self.lock();
                let aged = h.background.iter().any(|t| t.elapsed() >= AGED);
                let mine = if background {
                    // The longest-waiting task first.
                    h.background.iter().min() == Some(&since) && (h.interactive == 0 || aged)
                } else {
                    !aged
                };
                if !h.busy && mine {
                    h.busy = true;
                    h.granted += 1;
                    h.waited_ms_max = h.waited_ms_max.max(since.elapsed().as_millis() as u64);
                    return Some(Permit(self.clone()));
                }
            }
            tokio::select! {
                _ = freed => {}
                _ = cancel.cancelled() => return None,
                // Ageing changes the order without anything being freed.
                _ = tokio::time::sleep(Duration::from_secs(1)) => {}
            }
        }
    }

    pub fn stats(&self) -> Value {
        let h = self.lock();
        json!({"busy": h.busy, "waiting_interactive": h.interactive, "waiting_background": h.background.len(), "granted": h.granted,
               "longest_wait_ms": h.waited_ms_max, "deepest_queue": h.queue_max})
    }
}

/// Free system memory, in MiB, as Linux reports it. `None` where it cannot be read.
pub fn available_mib() -> Option<u64> {
    let text = std::fs::read_to_string("/proc/meminfo").ok()?;
    text.lines()
        .find_map(|l| l.strip_prefix("MemAvailable:"))?
        .split_whitespace()
        .next()?
        .parse::<u64>()
        .ok()
        .map(|k| k / 1024)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn one_at_a_time_interactive_first_and_a_cancelled_waiter_leaves() {
        let g = Arc::new(Gate::default());
        let never = CancelToken::new();
        let first = g.acquire(true, &never).await.unwrap();
        let order = Arc::new(Mutex::new(vec![]));
        let spawn = |background: bool, name: &'static str| {
            let (g, order) = (g.clone(), order.clone());
            tokio::spawn(async move {
                let _p = g.acquire(background, &CancelToken::new()).await.unwrap();
                order.lock().unwrap().push(name);
            })
        };
        let b = spawn(true, "task");
        tokio::time::sleep(Duration::from_millis(30)).await;
        let i = spawn(false, "person");
        tokio::time::sleep(Duration::from_millis(30)).await;
        let stop = CancelToken::new();
        let cancelled = tokio::spawn({
            let (g, stop) = (g.clone(), stop.clone());
            async move { g.acquire(false, &stop).await.is_none() }
        });
        tokio::time::sleep(Duration::from_millis(30)).await;
        stop.cancel(docket_proto::task::CancelSource::User);
        assert!(cancelled.await.unwrap());
        drop(first);
        i.await.unwrap();
        b.await.unwrap();
        assert_eq!(*order.lock().unwrap(), ["person", "task"]);
        assert_eq!(g.stats()["waiting_interactive"], 0);
    }
}
