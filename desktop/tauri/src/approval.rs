//! Approval. The web view can only ask for an action to be *reviewed*. What is shown comes from the daemon, the decision is
//! made on a native dialog, and it travels on the private descriptor the daemon handed to this process. No command takes a
//! yes or no, and none takes the text of the action.
use crate::daemon;
use serde_json::{json, Value};
use std::io::{BufRead, Write};
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::sync::Mutex;
use std::time::{Duration, Instant};

static CHANNEL: Mutex<Option<UnixStream>> = Mutex::new(None);

/// Take the channel the daemon handed over. Must run first, before any thread or child process exists.
pub fn adopt() {
    use std::os::fd::FromRawFd;
    let Some(fd) = std::env::var("DOCKET_APPROVAL_FD").ok().and_then(|v| v.parse::<i32>().ok()) else { return };
    std::env::remove_var("DOCKET_APPROVAL_FD");
    // SAFETY: a process flag, a flag on the named descriptor, and ownership of that descriptor, which the daemon passed to
    // this process for this purpose. F_SETFD fails if it is not open. CLOEXEC keeps it out of WebKit's child processes.
    unsafe {
        libc::prctl(libc::PR_SET_DUMPABLE, 0, 0, 0, 0);
        if fd > 2 && libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) == 0 {
            *CHANNEL.lock().unwrap_or_else(std::sync::PoisonError::into_inner) = Some(UnixStream::from_raw_fd(fd));
        }
    }
}

pub fn available() -> bool {
    CHANNEL.lock().unwrap_or_else(std::sync::PoisonError::into_inner).is_some()
}

/// What the dialog shows and what an approval is bound to.
#[derive(Debug, Clone, PartialEq)]
pub struct Proposal {
    pub id: String,
    pub digest: String,
    pub rows: Vec<(String, String)>,
    pub expires_in: Duration,
    /// A memory or schedule proposal, not an action: confirmed with `consent` on the same channel.
    pub consent: bool,
}

/// Make control and direction-changing characters visible, so the text cannot look like something it is not.
pub fn visible(text: &str) -> String {
    text.chars()
        .map(|c| {
            let hidden = (c.is_control() && c != '\n' && c != '\t')
                || matches!(c, '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{2069}' | '\u{feff}');
            if hidden { format!("\\u{{{:04x}}}", c as u32) } else { c.to_string() }
        })
        .collect()
}

/// The pending action with this id, as the daemon holds it now. `Err` if it is not awaiting approval.
pub fn pending(socket: &Path, action: &str) -> Result<Proposal, String> {
    daemon::id(action)?;
    let listed = daemon::call(socket, "GET", "/v1/kernel/actions", None)?;
    read(&listed, action)
}

pub fn read(listed: &Value, action: &str) -> Result<Proposal, String> {
    let found = listed["actions"].as_array().into_iter().flatten().find(|a| a["id"] == action).ok_or("There is no such action.")?;
    if found["state"] != "awaiting_approval" {
        return Err("It is no longer waiting for approval.".into());
    }
    let digest = found["digest"].as_str().filter(|d| !d.is_empty()).ok_or("The action has no digest.")?.to_string();
    let rows: Vec<(String, String)> = found["preview"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|row| Some((visible(row[0].as_str()?), visible(row[1].as_str()?))))
        .collect();
    let left = found["expires_in_ms"].as_u64().unwrap_or(0);
    if rows.is_empty() || left == 0 {
        return Err("The approval has expired or has nothing to show.".into());
    }
    Ok(Proposal { id: action.to_string(), digest, rows, expires_in: Duration::from_millis(left), consent: false })
}

/// The memory or schedule proposal with this id, as the daemon holds it now.
pub fn proposal(socket: &Path, id: &str) -> Result<Proposal, String> {
    daemon::id(id)?;
    let held = daemon::call(socket, "GET", "/v1/kernel/memory?session_id=local", None)?;
    read_proposal(&held, id)
}

pub fn read_proposal(held: &Value, id: &str) -> Result<Proposal, String> {
    let found = held["proposals"].as_array().into_iter().flatten().find(|p| p["id"] == id).ok_or("That proposal is not waiting any more.")?;
    let text = |k: &str| found[k].as_str().filter(|v| !v.is_empty()).map(visible).ok_or("The proposal has nothing to show.");
    let digest = found["digest"].as_str().filter(|d| !d.is_empty()).ok_or("The proposal has no digest.")?.to_string();
    let left = found["expires_in_ms"].as_u64().filter(|l| *l > 0).ok_or("The proposal has expired.")?;
    let rows = vec![("Change".to_string(), text("kind")?), ("Details".to_string(), text("asks")?)];
    Ok(Proposal { id: id.to_string(), digest, rows, expires_in: Duration::from_millis(left), consent: true })
}

fn current(socket: &Path, shown: &Proposal) -> Result<Proposal, String> {
    if shown.consent { proposal(socket, &shown.id) } else { pending(socket, &shown.id) }
}

/// Whether what the dialog shows is still what would be done.
pub fn unchanged(socket: &Path, shown: &Proposal) -> bool {
    current(socket, shown).is_ok_and(|now| now.digest == shown.digest)
}

/// One dialog at a time, and a pause after one closes, so a page cannot bury the user in them.
#[derive(Default)]
pub struct Gate {
    state: Mutex<(bool, Option<Instant>)>,
}

pub const PAUSE: Duration = Duration::from_secs(2);

impl Gate {
    /// Claims the one place for a dialog and says how long to wait before opening it, so that two confirmations in a
    /// row are paced instead of failing.
    pub fn enter(&self, now: Instant) -> Result<Duration, String> {
        let mut s = self.state.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
        if s.0 {
            return Err("A confirmation is already open.".into());
        }
        s.0 = true;
        Ok(s.1.map_or(Duration::ZERO, |closed| PAUSE.saturating_sub(now.duration_since(closed))))
    }

    pub fn leave(&self, now: Instant) {
        *self.state.lock().unwrap_or_else(std::sync::PoisonError::into_inner) = (false, Some(now));
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Choice {
    Approve,
    Reject,
    Close,
}

/// Send one decision. A half-finished exchange ends the channel: the next reply would be read for the wrong request.
fn send(op: &str, id: &str, digest: &str) -> Result<(u16, Value), String> {
    let lost = || "The approval channel to the assistant was lost. Close this window and start again.".to_string();
    let mut held = CHANNEL.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    let stream = held.as_mut().ok_or("This window cannot approve: the service did not open it.")?;
    let out = exchange(stream, op, id, digest).ok_or_else(lost);
    if out.is_err() {
        *held = None;
    }
    out
}

fn exchange(stream: &mut UnixStream, op: &str, id: &str, digest: &str) -> Option<(u16, Value)> {
    stream.set_read_timeout(Some(Duration::from_secs(120))).ok()?;
    stream.write_all((json!({"op": op, "id": id, "digest": digest}).to_string() + "\n").as_bytes()).ok()?;
    let mut reply = String::new();
    std::io::BufReader::new(stream).read_line(&mut reply).ok()?;
    let v: Value = serde_json::from_str(&reply).ok()?;
    Some((v["status"].as_u64()? as u16, v["body"].clone()))
}

/// Carry out the user's choice on exactly what was shown. The action is read again first; the daemon checks the digest,
/// expiry, session, permission and single use itself.
pub fn settle(socket: &Path, shown: &Proposal, choice: Choice) -> Result<Value, String> {
    let op = match choice {
        Choice::Close => return Ok(json!({"decision": "none"})),
        Choice::Approve => {
            let now = current(socket, shown)?;
            if now.digest != shown.digest || now.rows != shown.rows {
                return Err("The proposal changed while you were reading it. Review it again.".into());
            }
            if shown.consent { "consent" } else { "approve" }
        }
        Choice::Reject => if shown.consent { "decline" } else { "reject" },
    };
    let (status, body) = send(op, &shown.id, &shown.digest)?;
    if !(200..300).contains(&status) {
        return Err(body["error"]["message"].as_str().unwrap_or("The decision was refused.").to_string());
    }
    let decision = if matches!(op, "approve" | "consent") { "approve" } else { "reject" };
    Ok(json!({"decision": decision, "message": body["message"], "action": body}))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn listed(state: &str, expires: u64) -> Value {
        json!({"actions": [{"id": "a1", "state": state, "digest": "d1", "expires_in_ms": expires,
            "preview": [["To", "x@example.test"], ["Message", "pay \u{202e}001$ now\u{0007}"]]}]})
    }

    #[test]
    fn only_a_pending_unexpired_action_can_be_shown() {
        let p = read(&listed("awaiting_approval", 5000), "a1").unwrap();
        assert_eq!(p.digest, "d1");
        assert_eq!(p.rows[1].1, "pay \\u{202e}001$ now\\u{0007}");
        assert!(read(&listed("approved", 5000), "a1").is_err());
        assert!(read(&listed("awaiting_approval", 0), "a1").is_err());
        assert!(read(&listed("awaiting_approval", 5000), "forged").is_err());
    }

    #[test]
    fn a_proposal_is_shown_from_the_daemons_record_only() {
        let held = json!({"proposals": [{"id": "p1", "digest": "d9", "expires_in_ms": 60000, "kind": "Save to memory", "asks": "Save this? \u{202e}x"}]});
        let p = read_proposal(&held, "p1").unwrap();
        assert!(p.consent && p.digest == "d9");
        assert_eq!(p.rows[1].1, "Save this? \\u{202e}x");
        assert!(read_proposal(&held, "forged").is_err());
        assert!(read_proposal(&json!({"proposals": [{"id": "p1", "digest": "d9", "expires_in_ms": 0, "kind": "k", "asks": "a"}]}), "p1").is_err());
    }

    #[test]
    fn dialogs_cannot_be_stacked_or_reopened_at_once() {
        let gate = Gate::default();
        let t = Instant::now();
        assert!(gate.enter(t).is_ok());
        assert!(gate.enter(t).is_err());
        gate.leave(t);
        assert_eq!(gate.enter(t + Duration::from_millis(500)).unwrap(), PAUSE - Duration::from_millis(500));
        assert!(gate.enter(t + PAUSE).is_err(), "the place is taken while one waits");
        gate.leave(t);
        assert_eq!(gate.enter(t + PAUSE).unwrap(), Duration::ZERO);
    }

    #[test]
    fn without_the_daemons_channel_nothing_can_be_approved() {
        assert!(!available());
        assert!(send("approve", "a1", "d1").unwrap_err().contains("cannot approve"));
    }
}
