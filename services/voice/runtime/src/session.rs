//! Turn identity, cancellation and the structured event log.
use std::fs::File;
use std::io::Write;
use std::os::fd::{AsFd, AsRawFd, OwnedFd};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use serde_json::{json, Value};

#[derive(Default)]
pub struct Cancel {
    flag: AtomicBool,
    socks: Mutex<Vec<OwnedFd>>,
}

impl Cancel {
    /// Works for TCP and Unix sockets alike.
    pub fn register(&self, s: &impl AsFd) -> std::io::Result<()> {
        let mut socks = self.socks.lock().unwrap();
        if self.is_cancelled() {
            return Err(std::io::Error::new(std::io::ErrorKind::Interrupted, "turn cancelled"));
        }
        socks.push(s.as_fd().try_clone_to_owned()?);
        Ok(())
    }
    pub fn cancel(&self) {
        let socks = self.socks.lock().unwrap();
        self.flag.store(true, Ordering::SeqCst);
        for s in socks.iter() {
            // SAFETY: the descriptor is owned by this list for as long as it is in it.
            unsafe { libc::shutdown(s.as_raw_fd(), libc::SHUT_RDWR) };
        }
    }
    pub fn is_cancelled(&self) -> bool {
        self.flag.load(Ordering::SeqCst)
    }
}

pub struct Turn {
    pub id: u64,
    pub cancel: Cancel,
}

pub struct Events {
    t0: Instant,
    current: AtomicU64,
    next: AtomicU64,
    pub stale_rejected: AtomicU64,
    log: Mutex<Option<File>>,
    tap: Mutex<Option<crossbeam_channel::Sender<(u64, String, Value)>>>,
    pub verbose: bool,
}

impl Events {
    pub fn new(log: Option<&str>, verbose: bool) -> anyhow::Result<Arc<Self>> {
        Ok(Arc::new(Events {
            t0: Instant::now(),
            current: AtomicU64::new(0),
            next: AtomicU64::new(1),
            stale_rejected: AtomicU64::new(0),
            // Append mode: the gateway empties this file when a document is removed, and later lines must start at the new end.
            log: Mutex::new(log.map(|p| File::create(&p).and_then(|_| File::options().append(true).open(&p))).transpose()?),
            tap: Mutex::new(None),
            verbose,
        }))
    }

    pub fn new_turn(&self) -> Arc<Turn> {
        let id = self.next.fetch_add(1, Ordering::SeqCst);
        self.current.store(id, Ordering::SeqCst);
        Arc::new(Turn { id, cancel: Cancel::default() })
    }

    /// Cancel a turn: nothing it produces after this is accepted.
    pub fn cancel_turn(&self, t: &Turn) {
        let _ = self.current.compare_exchange(t.id, 0, Ordering::SeqCst, Ordering::SeqCst);
        t.cancel.cancel();
    }

    /// Observe events as they are accepted (used by the harnesses).
    pub fn tap(&self, to: Option<crossbeam_channel::Sender<(u64, String, Value)>>) {
        *self.tap.lock().unwrap() = to;
    }

    fn write(&self, turn: u64, kind: &str, data: Value) {
        if let Some(t) = self.tap.lock().unwrap().as_ref() {
            let _ = t.send((turn, kind.to_string(), data.clone()));
        }
        let line = json!({"t_ms": (self.t0.elapsed().as_secs_f64() * 1e4).round() / 10.0, "turn": turn, "event": kind, "data": data});
        if let Some(f) = self.log.lock().unwrap().as_mut() {
            let _ = writeln!(f, "{line}");
        }
        if self.verbose {
            eprintln!("{line}");
        }
    }

    /// Session-level or lifecycle event.
    pub fn emit(&self, turn: u64, kind: &str, data: Value) {
        self.write(turn, kind, data);
    }

    /// Output of a turn (transcript, token, audio). Returns false, and drops it, if the turn is no longer current.
    pub fn content(&self, turn: &Turn, kind: &str, data: Value) -> bool {
        if turn.cancel.is_cancelled() || self.current.load(Ordering::SeqCst) != turn.id {
            self.stale_rejected.fetch_add(1, Ordering::SeqCst);
            return false;
        }
        self.write(turn.id, kind, data);
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn content_from_an_old_or_cancelled_turn_is_rejected() {
        let ev = Events::new(None, false).unwrap();
        let a = ev.new_turn();
        assert!(ev.content(&a, "token", json!("x")));
        let b = ev.new_turn();
        assert!(!ev.content(&a, "token", json!("late")));
        ev.cancel_turn(&b);
        assert!(!ev.content(&b, "audio", json!(1)));
        assert_eq!(ev.stale_rejected.load(Ordering::SeqCst), 2);
    }

    #[test]
    fn cancel_unblocks_a_pending_read() {
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        let ev = Events::new(None, false).unwrap();
        let t = ev.new_turn();
        let t2 = t.clone();
        let h = std::thread::spawn(move || crate::http::request(port, "GET", "/", "text/plain", b"", Some(&t2.cancel)).is_err());
        let _held = l.accept().unwrap();
        std::thread::sleep(std::time::Duration::from_millis(50));
        let at = Instant::now();
        ev.cancel_turn(&t);
        assert!(h.join().unwrap());
        assert!(at.elapsed().as_millis() < 200);
    }
}
