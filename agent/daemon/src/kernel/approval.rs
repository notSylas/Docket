//! Permission for one operation, once. It is bound by digest to everything that would be executed, it expires, and only
//! the local approval control consumes it: no words in a conversation, typed or spoken, and nothing a model writes.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub const TTL_MS: u64 = 120_000;

/// SHA-256 over a canonical serialisation: maps are ordered, so equal operations give equal digests.
pub fn digest(
    tool: &str,
    version: u32,
    principal: &str,
    account: &str,
    resource: &str,
    args: &BTreeMap<String, String>,
    precondition: &str,
) -> String {
    let canonical = serde_json::json!([
        tool,
        version,
        principal,
        account,
        resource,
        args,
        precondition
    ])
    .to_string();
    ring::digest::digest(&ring::digest::SHA256, canonical.as_bytes())
        .as_ref()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Approval {
    pub action_id: String,
    pub bound: String,
    pub session: String,
    pub issued_ms: u64,
    pub expires_ms: u64,
    pub used_ms: Option<u64>,
    /// The channel that granted it: an approval window of this service, or the labelled test route.
    #[serde(default)]
    pub granted_by: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Refusal {
    Used,
    Expired,
    OtherOperation,
    Changed,
}

impl Refusal {
    pub fn say(self) -> &'static str {
        match self {
            Refusal::Used => "that approval has already been used",
            Refusal::Expired => "the approval window has passed; ask again for a fresh preview",
            Refusal::OtherOperation => "that is not the pending operation",
            Refusal::Changed => "what would be done has changed since it was shown",
        }
    }
}

impl Approval {
    pub fn issue(action_id: &str, bound: &str, session: &str, now_ms: u64, ttl_ms: u64) -> Self {
        Approval {
            action_id: action_id.into(),
            bound: bound.into(),
            session: session.into(),
            issued_ms: now_ms,
            expires_ms: now_ms + ttl_ms,
            used_ms: None,
            granted_by: String::new(),
        }
    }

    /// Single use, this operation, unexpired, unchanged.
    pub fn consume(&mut self, action_id: &str, bound: &str, now_ms: u64) -> Result<(), Refusal> {
        if self.used_ms.is_some() {
            return Err(Refusal::Used);
        }
        if now_ms > self.expires_ms {
            return Err(Refusal::Expired);
        }
        if action_id != self.action_id {
            return Err(Refusal::OtherOperation);
        }
        if bound != self.bound {
            return Err(Refusal::Changed);
        }
        self.used_ms = Some(now_ms);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn once_for_this_operation_only_while_it_lasts() {
        let fresh = || Approval::issue("a1", "h", "s", 0, TTL_MS);
        assert_eq!(fresh().consume("a2", "h", 1), Err(Refusal::OtherOperation));
        assert_eq!(fresh().consume("a1", "changed", 1), Err(Refusal::Changed));
        assert_eq!(
            fresh().consume("a1", "h", TTL_MS + 1),
            Err(Refusal::Expired)
        );
        let mut a = fresh();
        assert_eq!(a.consume("a1", "h", 1), Ok(()));
        assert_eq!(a.consume("a1", "h", 2), Err(Refusal::Used));
    }

    #[test]
    fn any_material_change_changes_the_digest() {
        let args = |to: &str| BTreeMap::from([("to".to_string(), to.to_string())]);
        let base = digest("mail.send", 1, "local", "work", "t1", &args("a@x"), "v1");
        assert_eq!(
            base,
            digest("mail.send", 1, "local", "work", "t1", &args("a@x"), "v1")
        );
        for other in [
            digest("mail.send", 2, "local", "work", "t1", &args("a@x"), "v1"),
            digest(
                "mail.send",
                1,
                "local",
                "personal",
                "t1",
                &args("a@x"),
                "v1",
            ),
            digest("mail.send", 1, "local", "work", "t2", &args("a@x"), "v1"),
            digest("mail.send", 1, "local", "work", "t1", &args("b@x"), "v1"),
            digest("mail.send", 1, "local", "work", "t1", &args("a@x"), "v2"),
        ] {
            assert_ne!(base, other);
        }
    }
}
