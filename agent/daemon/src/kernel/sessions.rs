//! Who a caller is. The principal is the local user: the socket is theirs alone (0600 in a 0700 folder). Within that,
//! `local` is the owner's own session, which their desktop, voice and terminal share on purpose. Any other session name
//! is only a claim, so it needs a key this service issued for it once. A process running as the same user can use
//! `local`, and could read the files directly anyway: that is outside what sessions protect.

use super::store;
use axum::http::HeaderMap;
use docket_platform::fsx::Private;
use ring::rand::{SecureRandom, SystemRandom};
use std::collections::BTreeMap;
use std::io::Write;
use std::path::PathBuf;
use std::sync::{Mutex, PoisonError};

pub const LOCAL: &str = "local";
pub const HEADER: &str = "x-docket-session-key";
const MAX_SESSIONS: usize = 64;

pub struct Sessions {
    path: PathBuf,
    /// Session name to the SHA-256 of its key.
    held: Mutex<BTreeMap<String, String>>,
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn digest(key: &str) -> String {
    hex(ring::digest::digest(&ring::digest::SHA256, key.as_bytes()).as_ref())
}

impl Sessions {
    pub fn open(dir: &std::path::Path) -> std::io::Result<Self> {
        let path = dir.join("sessions.json");
        let held = match std::fs::read(&path) {
            Ok(raw) => serde_json::from_slice(&raw).map_err(std::io::Error::other)?,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => BTreeMap::new(),
            Err(e) => return Err(e),
        };
        Ok(Self {
            path,
            held: Mutex::new(held),
        })
    }

    /// The new key for an unclaimed name. It is shown once and only its digest is kept.
    pub fn issue(&self, session: &str) -> Result<String, &'static str> {
        if session == LOCAL || !store::valid_id(session) {
            return Err("not a session name that can be claimed");
        }
        let mut held = self.held.lock().unwrap_or_else(PoisonError::into_inner);
        if held.contains_key(session) {
            return Err("that session is already claimed");
        }
        if held.len() >= MAX_SESSIONS {
            return Err("too many sessions");
        }
        let mut raw = [0u8; 32];
        SystemRandom::new()
            .fill(&mut raw)
            .map_err(|_| "no randomness")?;
        let key = hex(&raw);
        held.insert(session.into(), digest(&key));
        let temp = self.path.with_extension("tmp");
        let write = || -> std::io::Result<()> {
            let mut f = std::fs::OpenOptions::new()
                .write(true)
                .create(true)
                .truncate(true)
                .private_mode(0o600)
                .open(&temp)?;
            f.write_all(&serde_json::to_vec(&*held)?)?;
            f.sync_all()?;
            std::fs::rename(&temp, &self.path)
        };
        if write().is_err() {
            held.remove(session);
            return Err("the session could not be recorded");
        }
        Ok(key)
    }

    pub fn admits(&self, session: &str, key: Option<&str>) -> bool {
        session == LOCAL
            || key.is_some_and(|k| {
                self.held
                    .lock()
                    .unwrap_or_else(PoisonError::into_inner)
                    .get(session)
                    .is_some_and(|d| *d == digest(k))
            })
    }

    pub fn admits_headers(&self, session: &str, headers: &HeaderMap) -> bool {
        self.admits(session, headers.get(HEADER).and_then(|v| v.to_str().ok()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_claim_and_its_key_outlive_a_restart_and_only_the_digest_is_kept() {
        let dir = tempfile::tempdir().unwrap();
        let key = Sessions::open(dir.path())
            .unwrap()
            .issue("desk-two")
            .unwrap();
        let after = Sessions::open(dir.path()).unwrap();
        assert!(
            after.admits("desk-two", Some(&key))
                && !after.admits("desk-two", None)
                && !after.admits("other", Some(&key))
        );
        assert!(after.issue("desk-two").is_err() && after.issue(LOCAL).is_err());
        assert!(!std::fs::read_to_string(dir.path().join("sessions.json"))
            .unwrap()
            .contains(&key));
    }
}
