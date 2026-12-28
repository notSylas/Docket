//! The authoritative session and turn record. One JSON file per conversation holds content and is deletable; the journal
//! holds lifecycle events only (ids, tool names and closed codes, never text).

use super::provenance::{Arg, Value as Figure};
use super::vault::Vault;
use docket_proto::api::Citation;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::io::Write;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::PathBuf;
use std::sync::{Mutex, PoisonError};
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Status {
    Running,
    Answered,
    Abstained,
    NeedsClarification,
    Denied,
    Failed,
    Cancelled,
    Superseded,
    Busy,
    BudgetExhausted,
}

/// A piece of cited evidence an answer rests on, kept so it can be re-checked before the answer is reused.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Evidence {
    pub chunk_id: String,
    pub version_id: String,
    #[serde(default)]
    pub document_id: String,
    pub name: String,
}

/// One tool execution: what was dispatched, with where each argument came from, and what came back.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Action {
    pub id: String,
    pub tool: String,
    pub version: u32,
    pub args: BTreeMap<String, Arg>,
    pub status: Status,
    pub task_id: Option<String>,
    /// Figures that came out of a verified result.
    #[serde(default)]
    pub values: Vec<Figure>,
    #[serde(default)]
    pub evidence: Vec<Evidence>,
    /// Actions whose figures this one used: revoking their source revokes this too.
    #[serde(default)]
    pub derived_from: Vec<String>,
    /// What happened to a cancelled execution: how the worker ended. Whether the model engine stopped cannot be seen.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cancellation: Option<serde_json::Value>,
    /// What a later "that email" or "the second one" can mean, most relevant first.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub entities: Vec<String>,
    /// How this action is described to the planner instead of its answer (no message text is carried forward).
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub brief: String,
}

/// One resolved question and the figure it produced: what a later "and April?" or "what is the difference?" is read from.
#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub struct Fact {
    /// The standalone question that was put to the library.
    pub question: String,
    /// The single figure the answer stated, when it stated exactly one (or one with a unit).
    pub value: Option<Figure>,
    /// The evidence versions the figure rests on.
    #[serde(default)]
    pub versions: Vec<String>,
    /// The citations of the answer the figure came from: what an arithmetic follow-up on it must carry. A fact without them is
    /// not an operand (nothing to cite).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub cites: Vec<Citation>,
}

/// The structured "refers to" of a document turn: what it asked, which facts it resolved, which library documents could
/// have answered it when it was ambiguous, and whether a scope switch replaced it. Kept in the one conversation store.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Thread {
    /// "ask", "difference" or "switch".
    pub kind: String,
    #[serde(default)]
    pub facts: Vec<Fact>,
    /// Documents (id, name) that each could have answered while the question was ambiguous: a pending clarification.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub pending: Vec<(String, String)>,
    /// The document (id, name) the turn was bound to by the user's choice.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pin: Option<(String, String)>,
    /// Names of the library documents the answers drew on.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub docs: Vec<String>,
    /// The turn asked for (or, on a scope switch, also re-computed) the difference of two earlier figures.
    #[serde(default)]
    pub difference: bool,
    /// The scope-switch turn that replaced this one: its figures are never carried forward.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub superseded_by: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Turn {
    pub id: String,
    pub request_id: String,
    /// What the user said, exactly. Nothing writes to this after the turn is accepted.
    pub original: String,
    pub normalized: String,
    pub channel: String,
    pub status: Status,
    /// What the planner proposed, before validation (absent on deterministic paths).
    pub proposal: Option<serde_json::Value>,
    /// How the planner related this request to the conversation.
    pub relation: String,
    /// Earlier actions the arguments were taken from.
    pub refers_to: Vec<String>,
    /// "deterministic" or "model".
    pub path: String,
    pub action: Option<Action>,
    pub answer: String,
    /// "documents", "computed", "library", "model" or "none".
    pub grounding: String,
    #[serde(default)]
    pub citations: Vec<Citation>,
    /// Why the proposal was narrowed or refused.
    #[serde(default)]
    pub notes: Vec<String>,
    /// The user did not receive this answer (superseded or cancelled), so it is never used as context.
    #[serde(default)]
    pub unpublished: bool,
    /// Saved memories this turn quoted or proposed: forgetting one erases the turn.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub memories: Vec<String>,
    /// This could be answered from the internet and looking things up is off: a client may offer to turn it on.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub lookup_off: bool,
    /// Its source was removed or changed; the answer is gone.
    #[serde(default)]
    pub revoked: bool,
    #[serde(default)]
    pub at_ms: u64,
    /// The mail account this turn drew on, so that everything from it can be erased.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_account: Option<String>,
    /// What the recogniser delivered, for a spoken request.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub heard: Option<serde_json::Value>,
    /// The typed question this turn asked, if it asked one with verified candidates.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub clarification: Option<super::clarify::Clarification>,
    /// The turn whose question this one answered or withdrew.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub settles: Option<String>,
    /// The worker's own closed `answer_outcome` for a document answer, passed through unchanged.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub outcome: Option<String>,
    /// Why a document answer is partial or missing, as the engine recorded it: closed codes, and per-document coverage of
    /// a question about several files. The window puts them in words.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub abstention_reason: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub warning_codes: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub citation_violations: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub completeness: Option<Box<docket_proto::api::Completeness>>,
    /// Structured follow-up state of a document turn.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub thread: Option<Thread>,
    /// The worker's opt-in development trace for a document turn, passed through unchanged (present only when the worker
    /// produced one: `DOCKET_DIAG_TRACE=1` or the `diagnostics` request flag). Never used as context for a later turn.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub diagnostic_trace: Option<serde_json::Value>,
    /// What a voice client reports it actually played of the reply.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub playback: Option<Box<Playback>>,
    /// This turn is one request of a message that held several.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub step: Option<Box<super::plan::Link>>,
    /// This turn asked the owner to agree to a change.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub asked_yes: bool,
    /// The reply's figure was worked out by the table engine from a file's rows; it is not a figure printed in the file.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub from_rows: bool,
    /// Set only in what a client is shown, never stored: that question has since been answered or has lapsed.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub settled: bool,
}

impl Turn {
    /// A request just accepted, with nothing yet decided about it.
    pub fn new(id: String, request_id: String, said: &str, channel: &str) -> Self {
        Turn {
            id,
            request_id,
            original: said.into(),
            normalized: said.split_whitespace().collect::<Vec<_>>().join(" "),
            channel: channel.into(),
            status: Status::Running,
            proposal: None,
            relation: String::new(),
            refers_to: vec![],
            path: "deterministic".into(),
            action: None,
            answer: String::new(),
            grounding: "none".into(),
            citations: vec![],
            notes: vec![],
            unpublished: false,
            lookup_off: false,
            revoked: false,
            at_ms: now_ms(),
            source_account: None,
            heard: None,
            clarification: None,
            settles: None,
            memories: vec![],
            outcome: None,
            abstention_reason: None,
            warning_codes: vec![],
            citation_violations: vec![],
            completeness: None,
            thread: None,
            diagnostic_trace: None,
            playback: None,
            step: None,
            asked_yes: false,
            from_rows: false,
            settled: false,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Playback {
    pub spoken: String,
    /// False when the reply was cut off before its end.
    pub completed: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Conversation {
    pub id: String,
    pub session: String,
    pub turns: Vec<Turn>,
    /// The name the user gave it; otherwise it is known by how it began.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    /// The documents ticked in a window, so that a spoken request is held to them too.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub scope: Vec<String>,
}

/// Bounds. A full conversation or library of conversations is refused, never trimmed behind the user's back.
pub const MAX_TURNS: usize = 400;
pub const MAX_CONVERSATIONS: usize = 200;
const JOURNAL_BYTES: u64 = 1 << 20;

pub fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

#[derive(Debug, Serialize)]
pub struct Summary {
    pub id: String,
    pub title: String,
    pub turns: usize,
    /// Turns that have finished: with `turns`, tells a client whether anything changed.
    pub finished: usize,
    pub updated_ms: u64,
    pub damaged: bool,
}

pub struct Store {
    vault: Vault,
    dir: PathBuf,
    lock: Mutex<()>,
}

pub fn valid_id(s: &str) -> bool {
    (1..=64).contains(&s.len())
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

impl Store {
    pub fn open(dir: PathBuf, vault: Vault) -> std::io::Result<Self> {
        std::fs::create_dir_all(dir.join("conversations"))?;
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700))?;
        let store = Self {
            dir,
            lock: Mutex::new(()),
            vault,
        };
        store.close_interrupted();
        Ok(store)
    }

    fn path(&self, id: &str) -> PathBuf {
        self.dir.join("conversations").join(format!("{id}.json"))
    }

    fn ids(&self) -> Vec<String> {
        let Ok(dir) = std::fs::read_dir(self.dir.join("conversations")) else {
            return vec![];
        };
        dir.flatten()
            .map(|e| e.path())
            .filter(|p| p.extension().is_some_and(|x| x == "json"))
            .filter_map(|p| p.file_stem().map(|s| s.to_string_lossy().into_owned()))
            .collect()
    }

    /// A turn still marked running belongs to a daemon that is gone. It never finished, and is recorded as such.
    fn close_interrupted(&self) {
        for id in self.ids() {
            let Ok(Some(mut c)) = self.read(&id) else {
                continue;
            };
            let mut changed = false;
            for t in c.turns.iter_mut().filter(|t| t.status == Status::Running) {
                t.status = Status::Failed;
                t.answer = "The service stopped before this finished.".into();
                t.unpublished = true;
                if let Some(a) = &mut t.action {
                    a.status = Status::Failed;
                }
                changed = true;
            }
            if changed && self.write(&c).is_ok() {
                self.journal(
                    "interrupted_turns_closed",
                    serde_json::json!({"conversation": id}),
                );
            }
        }
    }

    /// `Ok(None)` when there is no such conversation; an error when its record exists and cannot be read, so that nothing
    /// is ever rebuilt over a damaged file.
    fn read(&self, id: &str) -> std::io::Result<Option<Conversation>> {
        match self.vault.read(&self.path(id)) {
            Ok(bytes) => serde_json::from_slice(&bytes)
                .map(Some)
                .map_err(std::io::Error::other),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(e) => Err(e),
        }
    }

    fn write(&self, c: &Conversation) -> std::io::Result<()> {
        // The development trace belongs to the response of the turn that asked for it; it is never kept with the conversation.
        let mut record = serde_json::to_value(c).map_err(std::io::Error::other)?;
        if let Some(turns) = record.get_mut("turns").and_then(|t| t.as_array_mut()) {
            for t in turns {
                if let Some(o) = t.as_object_mut() {
                    o.remove("diagnostic_trace");
                }
            }
        }
        self.vault.write(
            &self.path(&c.id),
            &serde_json::to_vec(&record).map_err(std::io::Error::other)?,
        )
    }

    /// Erase what every turn took from a connected mail account (`None`: from any). Returns how many were erased.
    pub fn erase_account(&self, account: Option<&str>) -> usize {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let mut n = 0;
        for id in self.ids() {
            let Ok(Some(mut c)) = self.read(&id) else {
                continue;
            };
            let mut changed = false;
            for t in &mut c.turns {
                let from = t
                    .source_account
                    .as_deref()
                    .is_some_and(|s| account.map_or(s.contains('@'), |a| a == s));
                if from && !t.revoked {
                    t.revoked = true;
                    erase(t);
                    changed = true;
                    n += 1;
                }
            }
            if changed && self.write(&c).is_err() {
                // What cannot be rewritten is removed rather than kept.
                let _ = std::fs::remove_file(self.path(&id));
            }
        }
        n
    }

    /// Erase every turn that quoted or proposed a memory that is now forgotten.
    /// Remove what rested on forgotten memories. A reply that lists saved entries loses only the lines that quote them;
    /// any other reply that used them may have reworded them, so it goes whole.
    pub fn erase_memories(&self, ids: &[String], said: &[String]) {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let quotes = |text: &str| {
            said.iter()
                .any(|s| !s.is_empty() && text.to_lowercase().contains(&s.to_lowercase()))
        };
        for conv in self.ids() {
            let Ok(Some(mut c)) = self.read(&conv) else {
                continue;
            };
            let mut changed = false;
            for t in &mut c.turns {
                if t.revoked || !t.memories.iter().any(|m| ids.contains(m)) {
                    continue;
                }
                let listing = t.grounding == "memory"
                    && said.iter().all(|s| !s.is_empty())
                    && quotes(&t.answer);
                let kept: Vec<&str> = t.answer.lines().filter(|l| !quotes(l)).collect();
                if listing && kept.iter().any(|l| l.starts_with('\u{2022}')) {
                    t.answer = format!("{}\n[a forgotten entry was removed]", kept.join("\n"));
                    t.memories.retain(|m| !ids.contains(m));
                    if quotes(&t.original) {
                        t.original = "[forgotten]".into();
                        t.normalized = t.original.clone();
                        t.heard = None;
                    }
                    t.notes
                        .retain(|n| !ids.iter().any(|id| n.contains(id.as_str())));
                } else {
                    t.revoked = true;
                    erase(t);
                    // The words that stated it go too.
                    t.original = "[forgotten]".into();
                    t.normalized = t.original.clone();
                    t.heard = None;
                    t.notes.clear();
                }
                changed = true;
            }
            if changed && self.write(&c).is_err() {
                let _ = std::fs::remove_file(self.path(&conv));
            }
        }
    }

    pub fn load(&self, id: &str) -> Option<Conversation> {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        self.read(id).ok().flatten()
    }

    pub fn damaged(&self, id: &str) -> bool {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        self.read(id).is_err()
    }

    /// Read, change and write one conversation under the store lock. The lock is never held across model or tool work.
    pub fn update<R>(
        &self,
        id: &str,
        session: &str,
        f: impl FnOnce(&mut Conversation) -> R,
    ) -> std::io::Result<R> {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let mut c = self.read(id)?.unwrap_or_else(|| Conversation {
            id: id.into(),
            session: session.into(),
            turns: vec![],
            title: None,
            scope: vec![],
        });
        let r = f(&mut c);
        self.write(&c)?;
        Ok(r)
    }

    /// Change a conversation only if it still exists: a turn that finishes after its conversation was deleted must not
    /// bring it back.
    pub fn amend(&self, id: &str, f: impl FnOnce(&mut Conversation)) -> std::io::Result<bool> {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let Some(mut c) = self.read(id)? else {
            return Ok(false);
        };
        f(&mut c);
        self.write(&c)?;
        Ok(true)
    }

    pub fn delete(&self, id: &str) -> bool {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let _ = std::fs::remove_file(self.path(id).with_extension("tmp"));
        std::fs::remove_file(self.path(id)).is_ok()
    }

    pub fn count(&self) -> usize {
        self.ids()
            .iter()
            .filter(|id| !id.starts_with("task-"))
            .count()
    }

    /// The conversations of a session; `about` keeps those whose name or published words hold it.
    pub fn list(&self, session: &str, about: Option<&str>) -> Vec<Summary> {
        let about = about.map(str::to_lowercase);
        let holds = |c: &Conversation| {
            about.as_ref().is_none_or(|q| {
                let has = |t: &str| t.to_lowercase().contains(q);
                c.title.as_deref().is_some_and(has)
                    || c.turns.iter().any(|t| {
                        has(&t.original) || (!t.unpublished && !t.revoked && has(&t.answer))
                    })
            })
        };
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let mut out: Vec<Summary> = self
            .ids()
            .into_iter()
            .filter_map(|id| match self.read(&id) {
                Ok(Some(c)) if c.session == session && !c.id.starts_with("task-") && holds(&c) => {
                    Some(Summary {
                        title: c.title.clone().unwrap_or_else(|| {
                            c.turns.first().map_or_else(
                                || "New conversation".into(),
                                |t| t.original.chars().take(60).collect(),
                            )
                        }),
                        turns: c.turns.len(),
                        finished: c
                            .turns
                            .iter()
                            .filter(|t| t.status != Status::Running)
                            .count(),
                        updated_ms: c.turns.last().map_or(0, |t| t.at_ms),
                        damaged: false,
                        id,
                    })
                }
                Ok(_) => None,
                Err(_) => Some(Summary {
                    id,
                    title: "Damaged record".into(),
                    turns: 0,
                    finished: 0,
                    updated_ms: 0,
                    damaged: true,
                }),
            })
            .collect();
        out.sort_by(|a, b| {
            b.updated_ms
                .cmp(&a.updated_ms)
                .then_with(|| a.id.cmp(&b.id))
        });
        out
    }

    /// The conversation a session is in: what a client that names none continues.
    pub fn current(&self, session: &str) -> Option<String> {
        let id = std::fs::read_to_string(self.dir.join(format!("current-{session}"))).ok()?;
        let id = id.trim().to_string();
        (valid_id(&id) && self.path(&id).exists()).then_some(id)
    }

    pub fn set_current(&self, session: &str, id: &str) -> std::io::Result<()> {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .mode(0o600)
            .open(self.dir.join(format!("current-{session}")))?
            .write_all(id.as_bytes())
    }

    /// Bytes held: conversation records and journal.
    pub fn bytes(&self) -> u64 {
        let size = |p: PathBuf| std::fs::metadata(p).map(|m| m.len()).unwrap_or(0);
        self.ids().iter().map(|id| size(self.path(id))).sum::<u64>()
            + size(self.dir.join("journal.jsonl"))
            + size(self.dir.join("journal.1.jsonl"))
    }

    /// Remove every stored answer that rests on any of these evidence versions, and everything computed from it.
    pub fn revoke_versions(&self, versions: &[String]) -> usize {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let mut n = 0;
        for id in self.ids() {
            let Ok(Some(mut c)) = self.read(&id) else {
                continue;
            };
            let gone: Vec<String> = c
                .turns
                .iter()
                .filter_map(|t| t.action.as_ref())
                .filter(|a| a.evidence.iter().any(|e| versions.contains(&e.version_id)))
                .map(|a| a.id.clone())
                .collect();
            let found = revoke_in(&mut c, gone);
            if found > 0 && self.write(&c).is_ok() {
                n += found;
            }
        }
        n
    }

    pub fn journal(&self, kind: &str, fields: serde_json::Value) {
        let mut rec = serde_json::json!({"t": SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0), "kind": kind});
        if let (Some(to), Some(from)) = (rec.as_object_mut(), fields.as_object()) {
            to.extend(from.clone());
        }
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let path = self.dir.join("journal.jsonl");
        if std::fs::metadata(&path).is_ok_and(|m| m.len() >= JOURNAL_BYTES) {
            let _ = std::fs::rename(&path, self.dir.join("journal.1.jsonl")); // one older file is kept
        }
        let done = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .mode(0o600)
            .open(path)
            .and_then(|mut f| writeln!(f, "{rec}"));
        if done.is_err() {
            tracing::warn!(target: "docketd::kernel", "journal write failed");
        }
    }
}

impl Turn {
    /// An answer that is withheld keeps no account of itself either; coverage names the files it came from.
    pub(super) fn drop_answer_details(&mut self) {
        self.abstention_reason = None;
        self.warning_codes.clear();
        self.citation_violations.clear();
        self.completeness = None;
        self.from_rows = false;
    }
}

/// Drop everything a turn took from its source. What the user said stays.
pub(super) fn erase(t: &mut Turn) {
    t.answer.clear();
    t.playback = None;
    t.citations.clear();
    t.drop_answer_details();
    t.proposal = None;
    t.clarification = None;
    if let Some(th) = &mut t.thread {
        // The questions are the user's own words; the figures, versions and candidates are content.
        th.pending.clear();
        th.pin = None;
        for f in &mut th.facts {
            f.value = None;
            f.versions.clear();
            f.cites.clear();
        }
    }
    if let Some(a) = &mut t.action {
        a.values.clear();
        a.evidence.clear();
        a.entities.clear();
        a.brief.clear();
        a.args.clear();
    }
}

/// Mark `gone` actions, and every action derived from them, as revoked and drop their content.
pub fn revoke_in(c: &mut Conversation, mut gone: Vec<String>) -> usize {
    let mut n = 0;
    for t in &mut c.turns {
        let Some(a) = &t.action else { continue };
        if gone.contains(&a.id) || a.derived_from.iter().any(|d| gone.contains(d)) {
            gone.push(a.id.clone());
            if !t.revoked {
                n += 1;
            }
            t.revoked = true;
            erase(t);
        }
    }
    n
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_restart_closes_unfinished_turns_keeps_damaged_records_and_rotates_the_journal() {
        let dir = tempfile::tempdir().unwrap();
        let store = Store::open(dir.path().into(), Vault::default()).unwrap();
        let turn = serde_json::json!({"id": "t1", "request_id": "r1", "original": "q", "normalized": "q", "channel": "typed", "status": "running",
            "proposal": null, "relation": "", "refers_to": [], "path": "model", "action": null, "answer": "", "grounding": "none"});
        store
            .update("c1", "local", |c| {
                c.turns.push(serde_json::from_value(turn).unwrap())
            })
            .unwrap();
        std::fs::write(dir.path().join("conversations/c2.json"), "{half").unwrap();
        std::fs::write(
            dir.path().join("journal.jsonl"),
            vec![b'x'; JOURNAL_BYTES as usize],
        )
        .unwrap();
        drop(store);

        let store = Store::open(dir.path().into(), Vault::default()).unwrap();
        let c = store.load("c1").unwrap();
        assert!(c.turns[0].status == Status::Failed && c.turns[0].unpublished);
        assert!(store.damaged("c2") && store.update("c2", "local", |_| ()).is_err());
        assert_eq!(
            std::fs::read_to_string(dir.path().join("conversations/c2.json")).unwrap(),
            "{half"
        );
        assert!(
            dir.path().join("journal.1.jsonl").exists()
                && std::fs::metadata(dir.path().join("journal.jsonl"))
                    .unwrap()
                    .len()
                    < 1000
        );
        assert_eq!(
            std::fs::metadata(dir.path().join("conversations/c1.json"))
                .unwrap()
                .permissions()
                .mode()
                & 0o777,
            0o600
        );
        assert!(store.list("local", None).iter().any(|s| s.damaged));
    }
}
