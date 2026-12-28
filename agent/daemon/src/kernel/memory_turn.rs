//! Remembering, recalling, correcting and forgetting in conversation. Nothing here asks the model: the wording is read
//! by rule, and anything that would change memory is shown first and done only on the owner's yes.

use super::cognition::Reading;
use super::memory::{self, Category, Provenance, Record, Source, Validity};
use super::{clock, execute, schedule, semantics, Context, Kernel, Run, Status, Turn};
use axum::extract::{Path, RawQuery, State};
use axum::http::HeaderMap;
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde_json::{json, Value};
use std::sync::{Arc, PoisonError};

#[derive(Clone, serde::Serialize, serde::Deserialize)]
pub enum Change {
    Save(Box<Record>),
    /// The records to delete, or to mark when they are only doubtful or withdrawn.
    Forget(Vec<String>),
    Mark(String, Validity),
    Schedule(Box<super::schedule::Job>),
}

#[derive(Clone, serde::Serialize, serde::Deserialize)]
pub struct Pending {
    pub id: String,
    pub conversation: String,
    pub preview: String,
    pub change: Change,
    pub at_ms: u64,
}

/// How long what was shown can still be agreed to.
const PENDING_MS: u64 = 15 * 60_000;
const PENDING_FILE: &str = "pending.json";
pub const MAX_PENDING: usize = 20;

/// The web window's turns. Its page renders text the model and documents wrote, so what it "types" can ask for a change
/// but can never agree to one: that takes the native confirmation, on the approval channel.
pub const WEB_CHANNEL: &str = "webview";

/// A proposal without the sentence telling the reader what to type.
fn asked(preview: &str) -> &str {
    preview
        .rsplit_once("Say \u{201c}")
        .map_or(preview, |p| p.0)
        .trim_end()
}

fn kind_of(change: &Change) -> &'static str {
    match change {
        Change::Save(r) if r.supersedes.is_some() => "Replace a saved memory",
        Change::Save(_) => "Save to memory",
        Change::Forget(_) => "Delete saved memory",
        Change::Mark(..) => "Mark a saved memory",
        Change::Schedule(_) => "Schedule",
    }
}

fn bare(said: &str) -> String {
    said.to_lowercase()
        .split(|c: char| !c.is_alphanumeric() && c != '\'')
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// The rest of the words after one of these openings, in the words as written.
fn after<'a>(said: &'a str, leads: &[&str]) -> Option<&'a str> {
    let low = said.to_ascii_lowercase();
    let skip = [
        "right, ",
        "okay, ",
        "ok, ",
        "and ",
        "also, ",
        "also ",
        "please ",
        "can you ",
        "could you ",
    ]
    .iter()
    .find(|p| low.starts_with(**p))
    .map_or(0, |p| p.len());
    leads
        .iter()
        .find(|l| low[skip..].starts_with(**l))
        .map(|l| {
            said[skip + l.len()..]
                .trim()
                .trim_end_matches(['.', '!'])
                .trim()
        })
}

/// "call me Raj", not "call me an ambulance" or "call me when you are done".
fn is_a_name(rest: &str) -> bool {
    let words: Vec<&str> = rest.split(' ').collect();
    words.len() <= 3
        && !words.first().is_some_and(|w| {
            [
                "a", "an", "the", "if", "when", "back", "later", "at", "in", "on", "tomorrow",
                "tonight", "after", "before", "as", "and", "up", "now", "today", "again",
            ]
            .contains(w)
        })
}

/// Two statements that differ in no more than one word on each side: the same matter, said again or corrected.
fn same_matter(a: &str, b: &str) -> bool {
    let words = |s: &str| {
        s.to_lowercase()
            .split(|c: char| !c.is_alphanumeric())
            .filter(|w| !w.is_empty())
            .map(String::from)
            .collect::<std::collections::BTreeSet<_>>()
    };
    let (a, b) = (words(a), words(b));
    a.difference(&b).count() <= 1 && b.difference(&a).count() <= 1
}

fn describe(r: &Record) -> String {
    let mut s = format!(
        "{} \u{2014} {} on {}",
        r.statement(),
        r.provenance.say(),
        clock::date(r.observed_ms)
    );
    match r.validity {
        Validity::Uncertain => s.push_str(", marked uncertain"),
        Validity::Disputed => s.push_str(", disputed"),
        Validity::Withdrawn => s.push_str(", withdrawn"),
        _ => {}
    }
    s
}

impl Kernel {
    /// What still waits for a yes, kept so that a restart does not silently drop it.
    pub(super) fn save_pending(&self) {
        let held = self
            .pending_memory
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        let written = serde_json::to_vec(&*held)
            .map_err(std::io::Error::other)
            .and_then(|b| self.vault.write(&self.dir.join(PENDING_FILE), &b));
        if written.is_err() {
            self.store.journal("pending_not_saved", json!({}));
        }
    }

    pub(super) fn load_pending(
        dir: &std::path::Path,
        vault: &super::vault::Vault,
    ) -> std::collections::HashMap<String, Vec<Pending>> {
        vault
            .read(&dir.join(PENDING_FILE))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default()
    }

    /// Whether this turn showed a change that is still held for the owner's yes.
    pub(super) fn awaits_yes(&self, session: &str, turn: &Turn) -> bool {
        self.pending_memory
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
            .get(session)
            .is_some_and(|held| held.iter().any(|p| turn.memories.contains(&p.id)))
    }

    /// Whether a change this turn asked about can still be agreed to.
    pub(super) fn still_asked(&self, session: &str, turn: &Turn) -> bool {
        let now = self.clock.now();
        self.pending_memory
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
            .get(session)
            .is_some_and(|held| {
                held.iter().any(|p| {
                    turn.memories.contains(&p.id) && now.saturating_sub(p.at_ms) < PENDING_MS
                })
            })
    }
}

impl Run<'_> {
    /// This conversation's live proposals, oldest first.
    fn waiting_here(&self) -> Vec<Pending> {
        let held = self
            .k
            .pending_memory
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        held.get(&self.session)
            .into_iter()
            .flatten()
            .filter(|p| {
                p.conversation == self.conv
                    && self.k.clock.now().saturating_sub(p.at_ms) < PENDING_MS
            })
            .cloned()
            .collect()
    }

    /// The reminders that are still only proposed.
    pub(super) fn unconfirmed_jobs(&self) -> Vec<String> {
        self.waiting_here()
            .iter()
            .filter_map(|p| match &p.change {
                Change::Schedule(job) => Some(format!("\u{2022} {}", job.say())),
                _ => None,
            })
            .collect()
    }

    /// The proposal a "yes" now is about: the one the last reply asked about, else the newest.
    fn pending(&self, context: &Context) -> Option<Pending> {
        let all = self.waiting_here();
        all.iter()
            .rev()
            .find(|p| {
                context
                    .turns
                    .last()
                    .is_some_and(|t| t.memories.contains(&p.id))
            })
            .or(all.last())
            .cloned()
    }

    /// After one is settled, say what else is still waiting and ask about the next, so that none is lost unnoticed.
    fn ask_next(&self, turn: &mut Turn) {
        let all = self.waiting_here();
        let Some(next) = all.last() else {
            return;
        };
        turn.memories.push(next.id.clone());
        let how = if turn.channel == WEB_CHANNEL {
            "Confirm it with the button, or say \u{201c}discard\u{201d}."
        } else {
            "Say \u{201c}yes\u{201d} or \u{201c}discard\u{201d}."
        };
        turn.answer.push_str(&format!(
            "\nStill waiting for your answer ({} left): {} {how}",
            all.len(),
            asked(&next.preview)
        ));
    }

    pub(super) fn propose_memory(
        &mut self,
        turn: &mut Turn,
        id: String,
        preview: String,
        change: Change,
    ) {
        turn.memories.push(id.clone());
        let p = Pending {
            id,
            conversation: self.conv.clone(),
            preview: preview.clone(),
            change,
            at_ms: self.k.clock.now(),
        };
        let mut held = self
            .k
            .pending_memory
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        let list = held.entry(self.session.clone()).or_default();
        // A new version of what was being asked about replaces it, so the old one cannot be agreed to by mistake.
        // Anything else stays waiting.
        list.retain(|o| {
            o.conversation != self.conv
                || !match (&o.change, &p.change) {
                    (Change::Schedule(a), Change::Schedule(b)) => a.id == b.id,
                    (Change::Save(a), Change::Save(b)) => {
                        same_matter(&a.statement(), &b.statement())
                    }
                    _ => false,
                }
        });
        list.push(p);
        if list.len() > MAX_PENDING {
            list.remove(0);
        }
        drop(held);
        self.k.save_pending();
        let shown = if turn.channel == WEB_CHANNEL {
            format!(
                "{} Confirm it with the button below, or say \u{201c}discard\u{201d}.",
                asked(&preview)
            )
        } else {
            preview
        };
        self.end(turn, Status::NeedsClarification, &shown);
    }

    /// A statement as a record that has not been agreed yet, or why it can't be one.
    fn draft(
        &self,
        turn: &Turn,
        statement: &str,
        provenance: Provenance,
        source: Source,
    ) -> Result<Record, &'static str> {
        let statement = &memory::visible(statement);
        if memory::secret(statement) {
            return Err("That looks like a password, key or token. I don't store those, so nothing has been saved.");
        }
        let statement = statement.trim();
        // "for project Atlas, ..." scopes it.
        let (project, statement) = match statement
            .strip_prefix("for project ")
            .or_else(|| statement.strip_prefix("For project "))
            .and_then(|r| r.split_once(", "))
        {
            Some((p, rest)) => (Some(p.to_string()), rest),
            None => (None, statement),
        };
        let p = memory::parse(statement);
        if statement.is_empty() || p.value.chars().count() > memory::MAX_VALUE {
            return Err("Tell me in a sentence what to remember.");
        }
        let now = self.k.clock.now();
        let low = statement.to_lowercase();
        let t = clock::local(now);
        let expires_ms = if low.ends_with(" for today") || low.contains(" just for today") {
            Some(clock::at(t.year, t.month, t.day + 1, 0, 0))
        } else {
            low.split_once(" until ")
                .and_then(|(_, d)| clock::read_date(d, now))
                .map(|(y, m, d)| clock::at(y, m, d + 1, 0, 0))
        };
        let provenance =
            if p.category == Category::Preference && provenance == Provenance::UserInstruction {
                Provenance::UserConfirmedPreference
            } else {
                provenance
            };
        Ok(Record {
            id: self.k.id(&format!("mem-{:x}", now)),
            owner: self.session.clone(),
            category: p.category,
            subject: p.subject,
            attribute: p.attribute,
            value: p.value,
            provenance,
            source,
            created_ms: now,
            observed_ms: now,
            expires_ms,
            confirmed: true,
            project,
            sensitivity: memory::sensitivity(statement),
            validity: Validity::Active,
            supersedes: None,
        })
        .map(|mut r| {
            if r.source.id.is_empty() {
                r.source.id = turn.id.clone();
            }
            r
        })
    }

    /// Show what would be saved. Where it disagrees with something held, it is offered as a replacement.
    fn offer_memory(&mut self, turn: &mut Turn, mut r: Record) {
        let held = self.k.memory.all(&self.session);
        let same = |o: &&Record| {
            o.validity == Validity::Active
                && r.attribute != "note"
                && r.attribute != "preference"
                && memory::terms(&o.subject) == memory::terms(&r.subject)
                && memory::terms(&o.attribute) == memory::terms(&r.attribute)
        };
        let old = held.iter().rev().find(same).cloned();
        if let Some(o) = old
            .as_ref()
            .filter(|o| o.value.eq_ignore_ascii_case(&r.value))
        {
            turn.memories.push(o.id.clone());
            return self.end(
                turn,
                Status::Answered,
                &format!("I already have that: {}.", describe(o)),
            );
        }
        let mut preview = match &old {
            Some(o) => {
                r.supersedes = Some(o.id.clone());
                r.subject = o.subject.clone();
                r.attribute = o.attribute.clone();
                format!(
                    "Replace \u{201c}{}\u{201d} ({} on {}) with \u{201c}{}\u{201d}?",
                    o.statement(),
                    o.provenance.say(),
                    clock::date(o.observed_ms),
                    r.statement()
                )
            }
            None => format!("Save this to memory? \u{201c}{}\u{201d}", r.statement()),
        };
        preview.push_str(&format!(
            " Kind: {}. Source: {}.",
            format!("{:?}", r.category).to_lowercase(),
            r.provenance.say()
        ));
        if let Some(e) = r.expires_ms {
            preview.push_str(&format!(" Expires {}.", clock::date(e - 1)));
        }
        if matches!(
            r.sensitivity,
            memory::Sensitivity::Health
                | memory::Sensitivity::Financial
                | memory::Sensitivity::Personal
                | memory::Sensitivity::Business
        ) {
            preview.push_str(&format!(
                " This is {} information.",
                format!("{:?}", r.sensitivity).to_lowercase()
            ));
        }
        preview.push_str(" Say \u{201c}save it\u{201d} or \u{201c}discard\u{201d}.");
        self.propose_memory(turn, r.id.clone(), preview, Change::Save(Box::new(r)));
    }

    /// Records the words name: a subject, a project, a kind, or what was last spoken of.
    fn named(&self, what: &str, context: &Context) -> Vec<Record> {
        let held = self.k.memory.all(&self.session);
        let what = bare(what);
        if what.contains("preference") {
            return held
                .into_iter()
                .filter(|r| r.category == Category::Preference)
                .collect();
        }
        let subject_of = [
            "who ", "what ", "when ", "where ", "which ", "whose ", "how ",
        ]
        .iter()
        .find_map(|q| what.strip_prefix(q))
        .unwrap_or(&what);
        let asked = memory::terms(subject_of);
        let generic = [
            "that",
            "that one",
            "that memory",
            "it",
            "this",
            "that deadline",
            "the deadline",
            "that note",
            "that preference",
        ]
        .contains(&what.as_str());
        if generic {
            let last = context
                .turns
                .iter()
                .rev()
                .find_map(|t| (!t.memories.is_empty()).then(|| t.memories.clone()))
                .unwrap_or_default();
            return held.into_iter().filter(|r| last.contains(&r.id)).collect();
        }
        let everything = what.starts_with("everything") || what.starts_with("all ");
        held.into_iter()
            .filter(|r| {
                let subject = memory::terms(&r.subject);
                let named = !subject.is_empty() && subject.iter().all(|t| asked.contains(t));
                let project = r
                    .project
                    .as_deref()
                    .is_some_and(|p| memory::terms(p).iter().all(|t| asked.contains(t)));
                // "forget the Atlas deadline" takes the deadline and leaves the rest of what is known about Atlas.
                let rest: Vec<&String> = asked
                    .iter()
                    .filter(|t| {
                        !subject.contains(t)
                            && !["everyt", "all", "projec", "memory", "rememb"]
                                .contains(&t.as_str())
                    })
                    .collect();
                let attribute = memory::terms(&r.statement());
                (named || project) && (everything || rest.iter().all(|t| attribute.contains(t)))
                    || !named && !rest.is_empty() && rest.iter().all(|t| attribute.contains(t))
            })
            .collect()
    }

    fn memory_lines(records: &[Record]) -> String {
        records
            .iter()
            .map(|r| format!("\u{2022} {}", describe(r)))
            .collect::<Vec<_>>()
            .join("\n")
    }

    /// Whether this turn was about memory, and has now been answered.
    pub(super) async fn memory_turn(&mut self, turn: &mut Turn, context: &Context) -> bool {
        let said = turn.normalized.clone();
        let words = bare(&said);
        let words = words.strip_prefix("please ").unwrap_or(&words);
        self.look_near(&said).await;

        if let Some(p) = self.pending(context) {
            let yes = [
                "save it",
                "yes save it",
                "save that",
                "yes",
                "yes please",
                "sure",
                "ok",
                "okay",
                "go ahead",
                "yes go ahead",
                "yeah",
                "yep",
                "please do",
                "confirm",
                "do it",
                "forget it now",
                "yes forget it",
                "yes forget them",
                "replace it",
                "yes replace it",
                "schedule it",
                "yes schedule it",
            ]
            .contains(&words);
            let no = [
                "discard",
                "discard it",
                "no",
                "no thanks",
                "don't save it",
                "do not save it",
                "don't",
                "never mind",
                "keep it",
                "cancel",
            ]
            .contains(&words);
            // "Yes" means yes to this only when it was the last thing asked.
            let just_asked = context
                .turns
                .last()
                .is_some_and(|t| t.memories.contains(&p.id));
            if (yes || no)
                && (just_asked
                    || words.contains("save")
                    || words.contains("discard")
                    || words.contains("forget")
                    || words.contains("replace")
                    || words.contains("schedule"))
            {
                if yes && turn.channel == WEB_CHANNEL {
                    turn.memories.push(p.id.clone());
                    self.end(turn, Status::NeedsClarification, &format!("Nothing is done yet: typing can't confirm this in this window. Use the Confirm button.\n{}", asked(&p.preview)));
                    return true;
                }
                // Agreeing in words that name another action ("schedule it" to a memory) is not agreement to this one.
                let other = yes
                    && if words.contains("schedule") {
                        !matches!(p.change, Change::Schedule(_))
                    } else if words.contains("save") || words.contains("replace") {
                        !matches!(p.change, Change::Save(_))
                    } else {
                        words.contains("forget") && !matches!(p.change, Change::Forget(_))
                    };
                if other {
                    turn.memories.push(p.id.clone());
                    self.end(
                        turn,
                        Status::NeedsClarification,
                        &format!(
                            "Nothing is done yet: that is not what I asked about.\n{}",
                            p.preview
                        ),
                    );
                    return true;
                }
                self.settle_pending(&p.id);
                if no {
                    turn.memories.push(p.id.clone());
                    self.end(
                        turn,
                        Status::Answered,
                        "All right, I haven't changed what I remember.",
                    );
                } else {
                    let (status, text) = match self.k.apply_memory(&self.session, p.change.clone())
                    {
                        Ok((ids, text)) => {
                            turn.memories.extend(ids);
                            (Status::Answered, text)
                        }
                        Err(e) => (Status::Failed, format!("I couldn't do that: {e}.")),
                    };
                    self.end(turn, status, &text);
                    if let Change::Forget(ids) = &p.change {
                        // This turn names what is gone, so it carries nothing and stays.
                        turn.memories.retain(|m| !ids.contains(m));
                    }
                }
                self.ask_next(turn);
                return true;
            }
        }

        if matches!(
            words,
            "turn memory off"
                | "stop using memory"
                | "disable memory"
                | "don't use memory"
                | "turn off memory"
                | "turn memory on"
                | "enable memory"
                | "turn on memory"
                | "use memory again"
        ) {
            let on = matches!(
                words,
                "turn memory on" | "enable memory" | "turn on memory" | "use memory again"
            );
            let text = if self.k.memory.set_enabled(&self.session, on).is_err() {
                "I couldn't record that setting."
            } else if on {
                "Memory is on again."
            } else {
                "Memory is off: I won't use or add to it until you turn it on. What is already saved stays until you forget it."
            };
            self.end(turn, Status::Answered, text);
            return true;
        }

        if let Some(what) = after(
            &said,
            &[
                "what do you remember about ",
                "what do you remember on ",
                "what do you know from memory about ",
            ],
        ) {
            let found: Vec<Record> = self
                .named(
                    &format!("everything about {}", what.trim_end_matches('?')),
                    context,
                )
                .into_iter()
                .filter(|r| r.validity != Validity::Superseded)
                .collect();
            let (found, meant) = if found.is_empty() {
                (self.near.clone(), true)
            } else {
                (found, false)
            };
            turn.memories.extend(found.iter().map(|r| r.id.clone()));
            let lead = if meant {
                "Nothing is saved under those words. This may be what you mean, from memory:"
            } else {
                "From memory:"
            };
            let text = if found.is_empty() {
                format!("I have nothing saved about {}.", what.trim_end_matches('?'))
            } else {
                format!("{lead}\n{}", Self::memory_lines(&found))
            };
            turn.grounding = "memory".into();
            self.end(turn, Status::Answered, &text);
            return true;
        }
        if matches!(
            words,
            "what do you remember"
                | "what do you remember about me"
                | "show my memories"
                | "list my memories"
                | "what have i asked you to remember"
        ) {
            let found: Vec<Record> = self
                .k
                .memory
                .all(&self.session)
                .into_iter()
                .filter(|r| r.validity != Validity::Superseded)
                .collect();
            let shown = &found[found.len().saturating_sub(12)..];
            turn.memories.extend(shown.iter().map(|r| r.id.clone()));
            let text = if found.is_empty() {
                "I haven't saved anything.".to_string()
            } else {
                format!(
                    "From memory ({} saved):\n{}",
                    found.len(),
                    Self::memory_lines(shown)
                )
            };
            turn.grounding = "memory".into();
            self.end(turn, Status::Answered, &text);
            return true;
        }
        if [
            "when did i tell you that",
            "when did i tell you",
            "why did you remember this",
            "why did you remember that",
            "why do you remember that",
            "how do you know that",
            "where did that come from",
            "where did you get that",
        ]
        .contains(&words)
        {
            let last = context
                .turns
                .iter()
                .rev()
                .find(|t| !t.memories.is_empty())
                .map(|t| t.memories.clone())
                .unwrap_or_default();
            let found: Vec<Record> = last
                .iter()
                .filter_map(|id| self.k.memory.get(&self.session, id))
                .collect();
            if found.is_empty() {
                return false;
            }
            let lines: Vec<String> = found
                .iter()
                .map(|r| {
                    let mut s = format!(
                        "\u{201c}{}\u{201d}: {} on {}",
                        r.statement(),
                        r.provenance.say(),
                        clock::date_time(r.observed_ms)
                    );
                    if let Some(old) = r
                        .supersedes
                        .as_ref()
                        .and_then(|id| self.k.memory.get(&self.session, id))
                    {
                        s.push_str(&format!(
                            ", replacing \u{201c}{}\u{201d} from {}",
                            old.value,
                            clock::date(old.observed_ms)
                        ));
                    }
                    s + ". It was saved because you agreed to it."
                })
                .collect();
            turn.memories.extend(found.iter().map(|r| r.id.clone()));
            turn.grounding = "memory".into();
            self.end(turn, Status::Answered, &lines.join("\n"));
            return true;
        }

        if let Some(what) = after(
            &said,
            &[
                "forget everything about ",
                "forget about ",
                "forget that ",
                "forget the ",
                "forget my ",
                "forget all my ",
                "delete the memory about ",
                "forget ",
            ],
        ) {
            // "Forget it, what is 2 plus 2" drops the previous subject and asks something else.
            let dropped = what.split_once([',', '.']).is_some_and(|(head, rest)| {
                matches!(head.trim(), "it" | "that" | "about it") && !rest.trim().is_empty()
            });
            if dropped {
                return false;
            }
            let what = if after(&said, &["forget everything about "]).is_some() {
                format!("everything about {what}")
            } else if what.is_empty() {
                "that".into()
            } else {
                what.to_string()
            };
            let what = if words.starts_with("forget that ") && memory::terms(&what).len() <= 1 {
                format!("that {what}")
            } else {
                what
            };
            let found = self.named(&what, context);
            if ["it", "about it"].contains(&what.as_str()) {
                return false;
            }
            if found.is_empty() {
                self.end(turn, Status::NeedsClarification, "I have nothing saved that matches, so there is nothing to forget. Say \u{201c}what do you remember\u{201d} to see what there is.");
                return true;
            }
            let ids: Vec<String> = found.iter().map(|r| r.id.clone()).collect();
            let preview = format!("Forget {}?\n{}\nSaved entries are deleted, with earlier versions. Here, listed lines quoting them are removed and other replies that used them are removed whole; reminders and notifications about them are deleted. Documents, task results and records of actions are not touched. Say \u{201c}yes, forget it\u{201d} or \u{201c}keep it\u{201d}.",
                                  if found.len() == 1 { "this".to_string() } else { format!("these {}", found.len()) }, Self::memory_lines(&found));
            turn.memories.extend(ids.clone());
            let id = self.k.id("forget");
            self.propose_memory(turn, id, preview, Change::Forget(ids));
            return true;
        }

        if matches!(
            words,
            "that's no longer true"
                | "that is no longer true"
                | "that's wrong"
                | "that is wrong"
                | "i'm not sure about that anymore"
                | "i am not sure about that anymore"
        ) {
            let found = self.named("that", context);
            let [r] = found.as_slice() else { return false };
            let to = if words.contains("not sure") {
                Validity::Uncertain
            } else {
                Validity::Withdrawn
            };
            let preview = format!("Mark \u{201c}{}\u{201d} as {}? It stops being used as current. Say \u{201c}yes\u{201d} or \u{201c}keep it\u{201d}.", r.statement(), format!("{to:?}").to_lowercase());
            turn.memories.push(r.id.clone());
            let id = self.k.id("mark");
            self.propose_memory(turn, id, preview, Change::Mark(r.id.clone(), to));
            return true;
        }

        // Spoken "update it" after "that's outdated" is often recognised as "updated".
        let outdated = words
            .strip_prefix("that's outdated ")
            .or_else(|| words.strip_prefix("that is outdated "))
            .is_some_and(|rest| rest.starts_with("updat"));
        if outdated
            || matches!(
                words,
                "update it" | "that's outdated" | "update that memory" | "update the memory"
            )
        {
            // The newer value is one actually seen since: a noted difference.
            let seen = context.turns.iter().rev().find_map(|t| {
                t.notes
                    .iter()
                    .find_map(|n| n.strip_prefix("memory-differs\u{1f}"))
                    .map(|n| (n.to_string(), t.id.clone()))
            });
            let Some((found, turn_id)) = seen else {
                self.end(turn, Status::NeedsClarification, "What is it now? Say it as a sentence, for example \u{201c}the deadline is now 20 January\u{201d}.");
                return true;
            };
            let mut parts = found.split('\u{1f}');
            let (Some(old), Some(value)) = (
                parts
                    .next()
                    .and_then(|id| self.k.memory.get(&self.session, id)),
                parts.next(),
            ) else {
                return false;
            };
            match self.draft(
                turn,
                &old.statement(),
                Provenance::VerifiedAppState,
                Source {
                    kind: "application".into(),
                    id: turn_id,
                    version: None,
                    also: vec![],
                },
            ) {
                Ok(mut r) => {
                    (r.subject, r.attribute, r.value, r.category) = (
                        old.subject.clone(),
                        old.attribute.clone(),
                        value.to_string(),
                        old.category,
                    );
                    self.offer_memory(turn, r);
                }
                Err(why) => self.end(turn, Status::Denied, why),
            }
            return true;
        }

        if let Some(n) = words
            .strip_prefix("remember the result of task ")
            .and_then(|n| n.parse::<u64>().ok())
        {
            if !self.k.memory.enabled(&self.session) {
                self.end(
                    turn,
                    Status::Denied,
                    "Memory is off. Say \u{201c}turn memory on\u{201d} first.",
                );
                return true;
            }
            let task = self.k.work.all().into_iter().find(|t| {
                t.number == n
                    && t.session == self.session
                    && t.state == super::work::State::Completed
                    && !t.result.is_empty()
            });
            let Some(task) = task else {
                self.end(
                    turn,
                    Status::NeedsClarification,
                    "I have no completed task with that number.",
                );
                return true;
            };
            let text = semantics_clip(&format!("{}: {}", task.title, task.result));
            match self.draft(
                turn,
                &text,
                Provenance::VerifiedTaskResult,
                Source {
                    kind: "task".into(),
                    id: task.id.clone(),
                    version: None,
                    also: vec![],
                },
            ) {
                Ok(mut r) => {
                    // "Discrepancy check: Atlas" is about Atlas.
                    let about = task
                        .title
                        .rsplit_once(": ")
                        .map_or(task.title.as_str(), |t| t.1)
                        .to_string();
                    (r.category, r.subject, r.attribute, r.value) =
                        (Category::Episodic, about, "note".into(), text);
                    self.offer_memory(turn, r);
                }
                Err(why) => self.end(turn, Status::Denied, why),
            }
            return true;
        }

        if matches!(
            words,
            "remember this"
                | "remember that"
                | "save that to memory"
                | "remember that result"
                | "add that to memory"
        ) {
            if !self.k.memory.enabled(&self.session) {
                self.end(
                    turn,
                    Status::Denied,
                    "Memory is off. Say \u{201c}turn memory on\u{201d} first.",
                );
                return true;
            }
            // Only something checked is taken from the last reply; the model's own wording is not a source.
            let from = context
                .turns
                .iter()
                .rev()
                .find(|t| matches!(t.status, Status::Answered) && t.memories.is_empty());
            let taken = from.and_then(|t| {
                let a = t.action.as_ref()?;
                if t.grounding == docket_proto::turn::UNVERIFIED_GROUNDING {
                    return None;
                }
                let provenance = if a.tool.starts_with("desk.") || a.tool.starts_with("browser.") {
                    Provenance::VerifiedAppState
                } else if t.grounding == "documents" {
                    Provenance::AuthorizedDocument
                } else if t.grounding == "computed" || a.task_id.is_some() {
                    Provenance::VerifiedTaskResult
                } else {
                    return None;
                };
                let quoted: Vec<&str> = t
                    .answer
                    .lines()
                    .filter_map(|l| l.strip_prefix("> "))
                    .filter(|l| !l.starts_with('#'))
                    .take(8)
                    .collect();
                let text = if quoted.is_empty() {
                    t.answer.clone()
                } else {
                    quoted.join("; ")
                };
                let title = t
                    .answer
                    .lines()
                    .filter_map(|l| l.strip_prefix("> "))
                    .next()
                    .unwrap_or("")
                    .trim_start_matches(['#', ' '])
                    .to_string();
                let mut versions = a.evidence.iter().map(|e| e.version_id.clone());
                let version = versions.next();
                let also = versions.collect();
                Some((
                    if title.is_empty() {
                        text.clone()
                    } else {
                        format!("{title}: {text}")
                    },
                    provenance,
                    Source {
                        kind: "turn".into(),
                        id: t.id.clone(),
                        version,
                        also,
                    },
                ))
            });
            let Some((text, provenance, source)) = taken else {
                self.end(turn, Status::NeedsClarification, "There is no checked result just above to save. Tell me what to remember, for example \u{201c}remember that the review is on Friday\u{201d}.");
                return true;
            };
            match self.draft(turn, &semantics_clip(&text), provenance, source) {
                Ok(mut r) => {
                    r.attribute = "note".into();
                    r.value = semantics_clip(&text);
                    self.offer_memory(turn, r);
                }
                Err(why) => self.end(turn, Status::Denied, why),
            }
            return true;
        }

        // A routine is one of the built-in jobs and what it is for. Nothing else can be saved as one, and running it goes
        // through the same task, permissions and approvals as asking for the job by hand.
        if let Some(rest) = after(
            &said,
            &[
                "save a routine called ",
                "save a routine named ",
                "create a routine called ",
            ],
        ) {
            let parsed = rest.split_once(": ").and_then(|(name, job)| {
                routine(job).map(|(kind, item)| (name.trim().to_string(), kind, item))
            });
            let Some((name, kind, item)) = parsed.filter(|p| !p.0.is_empty() && !p.2.is_empty())
            else {
                let known: Vec<&str> = ROUTINES.iter().map(|r| r.0).collect();
                self.end(turn, Status::NeedsClarification, &format!("A routine is one of: {}, followed by \u{201c}for\u{201d} and what it is about. For example \u{201c}save a routine called morning check: discrepancy check for Atlas\u{201d}.", known.join(", ")));
                return true;
            };
            if !self.k.memory.enabled(&self.session) {
                self.end(
                    turn,
                    Status::Denied,
                    "Memory is off. Say \u{201c}turn memory on\u{201d} first.",
                );
                return true;
            }
            match self.draft(
                turn,
                &format!("{name} routine is {kind} for {item}"),
                Provenance::UserInstruction,
                Source {
                    kind: "turn".into(),
                    id: String::new(),
                    version: None,
                    also: vec![],
                },
            ) {
                Ok(mut r) => {
                    (r.category, r.subject, r.attribute, r.value) = (
                        Category::Procedural,
                        name,
                        "routine".into(),
                        format!("{kind} for {item}"),
                    );
                    self.offer_memory(turn, r);
                }
                Err(why) => self.end(turn, Status::Denied, why),
            }
            return true;
        }
        if let Some(name) =
            after(&said, &["run my ", "run the "]).and_then(|r| r.strip_suffix(" routine"))
        {
            let found = self
                .k
                .memory
                .all(&self.session)
                .into_iter()
                .rev()
                .find(|r| {
                    r.category == Category::Procedural
                        && r.current(self.k.clock.now())
                        && r.subject.eq_ignore_ascii_case(name)
                });
            let job = found
                .as_ref()
                .filter(|_| self.k.memory.enabled(&self.session))
                .and_then(|r| routine(&r.value));
            let (Some(record), Some((kind, item))) = (found, job) else {
                self.end(
                    turn,
                    Status::NeedsClarification,
                    "I have no saved routine by that name.",
                );
                return true;
            };
            turn.memories.push(record.id);
            let goal = ROUTINES.iter().find(|r| r.0 == kind).map_or("", |r| r.1);
            let reading = Reading {
                goal: goal.into(),
                item,
                property: String::new(),
                value: String::new(),
                text: String::new(),
                replaces: false,
                recorded: Value::Null,
            };
            self.start_task(turn, &reading);
            return true;
        }

        let stated = after(
            &said,
            &[
                "remember that ",
                "remember: ",
                "remember, ",
                "keep in mind that ",
                "keep in mind ",
                "make a note that ",
                "save to memory that ",
                "remember ",
            ],
        )
        // "Note that …" is as often a remark; with the resolver on, it decides.
        .or_else(|| {
            (!self.k.cognition)
                .then(|| after(&said, &["note that "]))
                .flatten()
        })
        .filter(|s| {
            !s.ends_with('?')
                && !["to ", "when ", "what ", "how ", "if ", "the last time"]
                    .iter()
                    .any(|p| s.to_lowercase().starts_with(p))
        });
        // "My dentist is Dr Rao" is offered for saving here: a model answers it with small talk and keeps nothing.
        let stated = stated.or_else(|| {
            (!said.ends_with('?') && !execute::is_question(&said) && names_someone(words))
                .then(|| said.trim_end_matches(['.', '!']))
        });
        let preference = stated.is_none()
            && (words.starts_with("i prefer ")
                || words.strip_prefix("call me ").is_some_and(is_a_name))
            && !said.ends_with('?');
        let correction = stated.is_none()
            && !said.ends_with('?')
            && !execute::is_question(&said)
            && (words.starts_with("actually ")
                || words.contains(" now not ")
                || words.contains(" is now ")
                || words.contains(" was moved to ")
                || words.contains(" has moved to "));
        let statement = match stated {
            Some(s) => Some(s.to_string()),
            None if preference => Some(said.clone()),
            None if correction => {
                let s = after(&said, &["actually, ", "actually "])
                    .unwrap_or(&said)
                    .to_string();
                let p = memory::parse(&s);
                // A correction is only of something held; anything else is left to be read as usual.
                self.k
                    .memory
                    .all(&self.session)
                    .iter()
                    .any(|r| {
                        r.validity == Validity::Active
                            && memory::terms(&r.subject) == memory::terms(&p.subject)
                            && memory::terms(&r.attribute) == memory::terms(&p.attribute)
                    })
                    .then_some(s)
            }
            None => None,
        };
        if let Some(statement) = statement {
            if !self.k.memory.enabled(&self.session) {
                self.end(
                    turn,
                    Status::Denied,
                    "Memory is off. Say \u{201c}turn memory on\u{201d} first.",
                );
                return true;
            }
            match self.draft(
                turn,
                &statement,
                Provenance::UserInstruction,
                Source {
                    kind: "turn".into(),
                    id: String::new(),
                    version: None,
                    also: vec![],
                },
            ) {
                Ok(r) => self.offer_memory(turn, r),
                Err(why) => {
                    // What was refused as a secret is not kept in the conversation either.
                    if memory::secret(&statement) {
                        turn.original = "[not kept: looked like a secret]".into();
                        turn.normalized = turn.original.clone();
                    }
                    self.end(turn, Status::Denied, why);
                }
            }
            return true;
        }

        // A question about something saved is answered from it, unless something live or a named source is in front.
        let asks = execute::is_question(&said) || said.ends_with('?');
        if asks
            && !super::web::in_browser(context)
            && !super::visual::points_at_it(&said)
            && !semantics::about_mail(&said)
            && ![
                "document", "file", "portal", "screen", "page", "browser", "library",
            ]
            .iter()
            .any(|w| bare(&said).split(' ').any(|x| x == *w))
        {
            let now = self.k.clock.now();
            let found = self.k.memory.recall(&self.session, &said, now);
            let asked = memory::terms(&said);
            let direct: Vec<&Record> = found.iter().filter(|r| r.attribute != "note" && r.category != Category::Preference
                && memory::terms(&r.subject).iter().all(|t| asked.contains(t)) && memory::terms(&r.attribute).iter().any(|t| asked.contains(t))
                // Every word of the question is accounted for, so "who reviewed the Atlas deadline" is not this.
                && asked.iter().all(|t| memory::terms(&format!("{} {}", r.subject, r.attribute)).contains(t) || ["deadli", "deadline", "lead", "status"].contains(&t.as_str()))).collect();
            if !direct.is_empty() {
                let lines: Vec<String> = direct
                    .iter()
                    .map(|r| {
                        let mut s = format!(
                            "From memory: {} ({} on {}).",
                            r.statement(),
                            r.provenance.say(),
                            clock::date(r.observed_ms)
                        );
                        let past = r.category == Category::Prospective
                            && clock::read_date(&r.value, r.observed_ms)
                                .is_some_and(|(y, m, d)| clock::at(y, m, d + 1, 0, 0) <= now);
                        if past {
                            s.push_str(" That date has passed.");
                        } else if r.provenance == Provenance::VerifiedAppState {
                            s.push_str(" That is the last known value; I haven't looked again.");
                        }
                        s
                    })
                    .collect();
                turn.memories.extend(direct.iter().map(|r| r.id.clone()));
                turn.grounding = "memory".into();
                self.end(turn, Status::Answered, &lines.join("\n"));
                return true;
            }
        }
        false
    }

    /// A request the resolver understood as being about memory, whatever its wording. The model's sentence is a
    /// proposal: it is kept only if the user's own words carry it, and only after they see it and agree.
    /// Offer to replace one saved fact. The new sentence may only use words the user said or the old fact already had.
    pub(super) fn offer_correction(&mut self, turn: &mut Turn, old: &Record, statement: &str) {
        let known = memory::terms(&format!("{} {}", turn.original, old.statement()));
        let new = memory::terms(statement);
        if statement.trim().is_empty()
            || new.iter().any(|w| !known.contains(w))
            || !semantics::unchecked_figures(
                statement,
                &format!("{} {}", turn.original, old.statement()),
                &[],
                false,
            )
            .is_empty()
        {
            return self.end(
                turn,
                Status::NeedsClarification,
                &format!(
                    "What should it say instead of \u{201c}{}\u{201d}?",
                    old.statement()
                ),
            );
        }
        let mut next = match self.draft(
            turn,
            statement,
            Provenance::UserInstruction,
            Source {
                kind: "turn".into(),
                id: String::new(),
                version: None,
                also: vec![],
            },
        ) {
            Ok(r) => r,
            Err(why) => return self.end(turn, Status::Denied, why),
        };
        if next.statement().eq_ignore_ascii_case(&old.statement()) {
            return self.end(
                turn,
                Status::Answered,
                &format!("I already have that: {}.", describe(old)),
            );
        }
        next.supersedes = Some(old.id.clone());
        turn.memories.push(old.id.clone());
        let preview = format!("Replace \u{201c}{}\u{201d} ({} on {}) with \u{201c}{}\u{201d}? Say \u{201c}save it\u{201d} or \u{201c}discard\u{201d}.",
                              old.statement(), old.provenance.say(), clock::date(old.observed_ms), next.statement());
        self.propose_memory(turn, next.id.clone(), preview, Change::Save(Box::new(next)));
    }

    /// "Perrin has taken over … from Ottoline", read as a change to a record that does not exist: if exactly one saved fact
    /// names the one being replaced, offer to correct that fact instead.
    pub(super) fn correction_instead(&mut self, turn: &mut Turn, value: &str) -> bool {
        let value = value.trim();
        let said = turn.original.clone();
        let has = |text: &str, word: &str| {
            text.split(|c: char| !c.is_alphanumeric())
                .any(|w| w.eq_ignore_ascii_case(word))
        };
        if value.is_empty() || value.contains(' ') || !has(&said, value) {
            return false;
        }
        let proper = |w: &str| w.len() > 2 && w.chars().next().is_some_and(char::is_uppercase);
        let found: Vec<(Record, String)> = self
            .k
            .memory
            .all(&self.session)
            .into_iter()
            .filter(|r| r.current(self.k.clock.now()) && !has(&r.statement(), value))
            .filter_map(|r| {
                let statement = r.statement();
                let replaced = statement
                    .split(|c: char| !c.is_alphanumeric())
                    .find(|w| proper(w) && has(&said, w))?
                    .to_string();
                Some((r, statement.replacen(&replaced, value, 1)))
            })
            .collect();
        let [(old, new)] = found.as_slice() else {
            return false;
        };
        self.offer_correction(turn, old, new);
        true
    }

    /// What is waiting to be seen, and what is scheduled.
    pub(super) fn notices_goal(&mut self, turn: &mut Turn) {
        let now = self.k.clock.now();
        let mut lines: Vec<String> = self
            .k
            .schedule
            .notices(&self.session)
            .into_iter()
            .filter(|n| !n.dismissed && n.snoozed_until.is_none_or(|t| t <= now))
            .map(|n| format!("\u{2022} {}", n.text))
            .collect();
        if lines.is_empty() {
            lines.push("No notifications are waiting.".into());
        }
        let jobs: Vec<String> = self
            .k
            .schedule
            .jobs(Some(&self.session))
            .into_iter()
            .filter(|j| j.open())
            .map(|j| format!("\u{2022} {}", j.say()))
            .collect();
        if !jobs.is_empty() {
            lines.push("Scheduled:".into());
            lines.extend(jobs);
        }
        self.end(turn, Status::Answered, &lines.join("\n"));
    }

    pub(super) fn memory_goal(
        &mut self,
        turn: &mut Turn,
        context: &Context,
        goal: &str,
        item: &str,
        text: &str,
    ) {
        match goal {
            "correct_memory" => {
                let what = if item.trim().is_empty() {
                    turn.original.clone()
                } else {
                    item.to_string()
                };
                let mut found = self.named(&what, context);
                if found.is_empty() {
                    found = self.recalled(&what).0;
                }
                found.retain(|r| r.current(self.k.clock.now()));
                match found.as_slice() {
                    [old] => {
                        let old = old.clone();
                        self.offer_correction(turn, &old, text)
                    }
                    [] => self.end(turn, Status::NeedsClarification, "I have nothing saved about that to correct. Say \u{201c}remember that \u{2026}\u{201d} to save it."),
                    many => {
                        let lines = Self::memory_lines(many);
                        self.end(turn, Status::NeedsClarification, &format!("Which one should change?\n{lines}"))
                    }
                }
            }
            "watch" => {
                let name = [item, text]
                    .into_iter()
                    .find(|n| !n.trim().is_empty())
                    .unwrap_or("");
                if !self.watch_named(turn, name) && !self.watch_project(turn) {
                    self.end(
                        turn,
                        Status::NeedsClarification,
                        "Which project should I watch? Name it.",
                    );
                }
            }
            "remember" => {
                if !self.k.memory.enabled(&self.session) {
                    return self.end(
                        turn,
                        Status::Denied,
                        "Memory is off. Say \u{201c}turn memory on\u{201d} first.",
                    );
                }
                let said: String = context
                    .turns
                    .iter()
                    .rev()
                    .take(2)
                    .map(|t| t.original.clone())
                    .chain([turn.original.clone()])
                    .collect::<Vec<_>>()
                    .join(" ");
                let mine = memory::terms(&said);
                let carried = memory::terms(text)
                    .iter()
                    .filter(|w| mine.contains(w))
                    .count();
                let added = !semantics::unchecked_figures(text, &said, &[], false).is_empty();
                if text.trim().is_empty() || added || carried * 3 < memory::terms(text).len() * 2 {
                    return self.end(turn, Status::NeedsClarification, "What exactly should I remember? Say it as one sentence starting \u{201c}remember that\u{201d}.");
                }
                match self.draft(
                    turn,
                    text,
                    Provenance::UserInstruction,
                    Source {
                        kind: "turn".into(),
                        id: String::new(),
                        version: None,
                        also: vec![],
                    },
                ) {
                    Ok(r) => self.offer_memory(turn, r),
                    Err(why) => self.end(turn, Status::Denied, why),
                }
            }
            "recall_memory" => {
                let subject = if item.trim().is_empty() {
                    turn.original.clone()
                } else {
                    item.to_string()
                };
                let (found, meant) = self.recalled(&subject);
                turn.memories.extend(found.iter().map(|r| r.id.clone()));
                turn.grounding = "memory".into();
                let lead = if meant {
                    "This may be what you mean, from memory:"
                } else {
                    "From memory:"
                };
                let answer = if found.is_empty() {
                    "I have nothing saved about that.".to_string()
                } else {
                    format!("{lead}\n{}", Self::memory_lines(&found))
                };
                self.end(turn, Status::Answered, &answer);
            }
            "forget_memory" => {
                let what = if item.trim().is_empty() {
                    "that".to_string()
                } else {
                    item.to_string()
                };
                turn.normalized = format!("forget about {what}");
                let found = self.named(&what, context);
                if found.is_empty() {
                    return self.end(
                        turn,
                        Status::NeedsClarification,
                        "I have nothing saved that matches, so there is nothing to forget.",
                    );
                }
                let ids: Vec<String> = found.iter().map(|r| r.id.clone()).collect();
                let preview = format!("Forget {}?\n{}\nSay \u{201c}yes, forget it\u{201d} or \u{201c}keep it\u{201d}.",
                                      if found.len() == 1 { "this".to_string() } else { format!("these {}", found.len()) }, Self::memory_lines(&found));
                turn.memories.extend(ids.clone());
                let id = self.k.id("forget");
                self.propose_memory(turn, id, preview, Change::Forget(ids));
            }
            _ => {
                let about = if text.trim().is_empty() { item } else { text };
                // Only what to be reminded of is taken from the model: not its own "remind me", nor a time it wrote.
                let mut about = about.trim().trim_end_matches(['.', '!']);
                for lead in [
                    "remind me about ",
                    "remind me to ",
                    "remind me of ",
                    "remind me that ",
                    "remind me ",
                ] {
                    if about.to_ascii_lowercase().starts_with(lead) {
                        about = &about[lead.len()..];
                        break;
                    }
                }
                let about = super::schedule::when(about, self.k.clock.now())
                    .map_or_else(|| about.to_string(), |w| w.rest);
                let about = about.as_str();
                // The time comes from the user's own words. Where those are not understood (another phrasing or
                // language), the resolver's English for it is used if it adds no figure, and is shown before anything is set.
                let timed =
                    super::schedule::when(&turn.original, self.k.clock.now()).or_else(|| {
                        let read = self.reading.value.clone();
                        let added =
                            !semantics::unchecked_figures(&read, &turn.original, &[], false)
                                .is_empty();
                        let digits = |s: &str| {
                            s.split(|c: char| !c.is_ascii_digit())
                                .filter(|d| !d.is_empty())
                                .map(String::from)
                                .collect::<Vec<_>>()
                        };
                        let said = digits(&turn.original);
                        (!added && digits(&read).iter().all(|d| said.contains(d)))
                            .then(|| super::schedule::when(&read, self.k.clock.now()))
                            .flatten()
                    });
                // "Let me know whenever something changes on the X project" is a watch, however it was read.
                let low = turn.original.to_lowercase();
                if low.split(|c: char| !c.is_alphanumeric()).any(|w| {
                    matches!(
                        w,
                        "change" | "changes" | "moves" | "update" | "updates" | "happens"
                    )
                }) {
                    // Their sentence may not say "project"; the reading of it does, about a name they used.
                    let read = super::schedule_turn::project_named(&format!("{text} {item}"));
                    if self.watch_project(turn)
                        || read.is_some_and(|name| self.watch_named(turn, &name))
                    {
                        return;
                    }
                }
                // A model that could not tell what was meant sometimes answers in the field for what to be reminded of.
                if ["I can", "I'm ", "I am ", "I need", "I don't", "I cannot"]
                    .iter()
                    .any(|lead| about.trim_start().starts_with(lead))
                {
                    return self.end(
                        turn,
                        Status::NeedsClarification,
                        "What should I remind you about, and when?",
                    );
                }
                // "Don't let me forget that …" with no time and no saved date is something to keep.
                let now = self.k.clock.now();
                if timed.is_none()
                    && !about.trim().is_empty()
                    && !self
                        .k
                        .memory
                        .recall(&self.session, about, now)
                        .iter()
                        .any(|r| r.category == Category::Prospective)
                {
                    return self.end(turn, Status::NeedsClarification, &format!("When should I remind you: \u{201c}{about}\u{201d}? Or say \u{201c}remember that \u{2026}\u{201d} to keep it without a time."));
                }
                if let Some(hour) = timed.as_ref().and_then(|w| w.unclear_hour) {
                    return self.end(
                        turn,
                        Status::NeedsClarification,
                        &super::schedule_turn::unclear(hour),
                    );
                }
                let words = match &timed {
                    Some(w) => format!(
                        "remind me about {about} on {}{}",
                        super::clock::date_time(w.at_ms),
                        match w.every_days {
                            _ if w.repeat.is_some() => format!(
                                " {}",
                                w.repeat
                                    .map(super::schedule::Repeat::say)
                                    .unwrap_or_default()
                            ),
                            0 => String::new(),
                            1 => " daily".into(),
                            7 => " weekly".into(),
                            n => format!(" every {n} days"),
                        }
                    ),
                    None => format!("remind me about {about}"),
                };
                if about.trim().is_empty() {
                    return self.end(
                        turn,
                        Status::NeedsClarification,
                        "Remind you of what, and when?",
                    );
                }
                turn.normalized = words;
                if !self.schedule_turn(turn) {
                    self.end(
                        turn,
                        Status::NeedsClarification,
                        "Say it as \u{201c}remind me about \u{2026} on \u{2026}\u{201d}.",
                    );
                }
            }
        }
    }

    fn settle_pending(&self, id: &str) {
        let mut held = self
            .k
            .pending_memory
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        if let Some(list) = held.get_mut(&self.session) {
            list.retain(|p| p.id != id);
        }
        drop(held);
        self.k.save_pending();
    }

    /// Where something just read from an application disagrees with what is saved, say so. Memory is not changed.
    pub(super) fn memory_against_live(&mut self, turn: &mut Turn) {
        let live = turn
            .action
            .as_ref()
            .is_some_and(|a| a.tool.starts_with("desk.") || a.tool.starts_with("browser."));
        if !live || turn.status != Status::Answered {
            return;
        }
        let shown = turn.answer.to_lowercase();
        let now = self.k.clock.now();
        for r in self.k.memory.recall(&self.session, &turn.answer, now) {
            let subject = r.subject.to_lowercase();
            let label = r
                .attribute
                .split_whitespace()
                .last()
                .unwrap_or("")
                .to_lowercase();
            if r.attribute == "note"
                || r.attribute == "preference"
                || subject.is_empty()
                || label.is_empty()
                || !shown.contains(&subject)
            {
                continue;
            }
            let seen = turn.answer.lines().find_map(|line| {
                let line = line.trim_start_matches(['>', ' ']);
                let (name, value) = line.split_once(':')?;
                name.trim()
                    .to_lowercase()
                    .ends_with(&label)
                    .then(|| value.trim().to_string())
            });
            let Some(seen) = seen.filter(|v| !v.is_empty()) else {
                continue;
            };
            let agree = match (
                clock::read_date(&seen, now),
                clock::read_date(&r.value, now),
            ) {
                (Some(a), Some(b)) => a == b,
                _ => seen.eq_ignore_ascii_case(&r.value),
            };
            if !agree {
                turn.answer.push_str(&format!("\n\nThis differs from memory: {} on {} that the {} {} is {}. What is shown now says {seen}. I haven't changed the memory; say \u{201c}update it\u{201d} to review that.",
                    r.provenance.say(), clock::date(r.observed_ms), r.subject, r.attribute, r.value));
                turn.notes
                    .push(format!("memory-differs\u{1f}{}\u{1f}{seen}", r.id));
                turn.memories.push(r.id.clone());
                break;
            }
        }
    }
}

const ROUTINES: [(&str, &str); 3] = [
    ("discrepancy check", "task_check"),
    ("workspace report", "task_report"),
    ("email follow-up", "task_followup"),
];

/// "discrepancy check for Atlas": the job and what it is for.
fn routine(text: &str) -> Option<(&'static str, String)> {
    let low = text.to_ascii_lowercase();
    let low = low.strip_prefix("a ").unwrap_or(&low);
    let at = text.len() - low.len();
    let (name, _) = ROUTINES.iter().find(|r| low.starts_with(r.0))?;
    let rest = text[at + name.len()..].trim_start();
    let item = ["for ", "of ", "about ", "on "]
        .iter()
        .find_map(|p| rest.strip_prefix(p))?;
    Some((name, item.trim().trim_end_matches(['.', '!']).to_string()))
}

fn semantics_clip(text: &str) -> String {
    super::clip(&semantics::without_closer(text), memory::MAX_VALUE - 10)
}

// ---- the desktop's view of it ---------------------------------------------------------------------------------------

impl Kernel {
    /// Everything one session holds, for its owner to look at. Nothing of another session's.
    pub(super) fn memory_state(&self, session: &str) -> Value {
        let now = self.clock.now();
        let records: Vec<Value> = self.memory.all(session).iter().rev().map(|r| json!({
            "id": r.id, "statement": r.statement(), "value": r.value, "category": r.category, "provenance": r.provenance.say(), "observed_ms": r.observed_ms,
            "expires_ms": r.expires_ms, "validity": r.validity, "current": r.current(now), "sensitivity": r.sensitivity, "project": r.project,
            "replaces": r.supersedes.as_ref().and_then(|id| self.memory.get(session, id)).map(|o| o.statement()),
        })).collect();
        let proposals: Vec<Value> = self.pending_memory.lock().unwrap_or_else(PoisonError::into_inner).get(session).into_iter().flatten()
            .filter(|p| now.saturating_sub(p.at_ms) < PENDING_MS).map(|p| json!({"id": p.id, "preview": p.preview, "conversation": p.conversation, "kind": kind_of(&p.change),
                "asks": asked(&p.preview), "digest": self.consent_digest(session, p), "expires_in_ms": PENDING_MS - now.saturating_sub(p.at_ms)})).collect();
        let jobs: Vec<Value> = self.schedule.jobs(Some(session)).iter().rev().map(|j| json!({
            "id": j.id, "say": j.say(), "state": j.state, "next_ms": j.next_ms, "last_ms": j.last_ms, "last_outcome": j.last_outcome, "open": j.open(),
        })).collect();
        let notices: Vec<Value> = self
            .schedule
            .notices(session)
            .iter()
            .rev()
            .filter(|n| !n.dismissed && n.snoozed_until.is_none_or(|t| t <= now))
            .map(|n| json!({"id": n.id, "job_id": n.job_id, "text": n.text, "at_ms": n.at_ms}))
            .collect();
        json!({"enabled": self.memory.enabled(session), "records": records, "proposals": proposals, "jobs": jobs, "notices": notices})
    }

    /// Binds a confirmation to exactly one proposal: whose it is, where it was made, what is shown, what would be done, and
    /// the saved records it would touch as they are now.
    fn consent_digest(&self, session: &str, p: &Pending) -> String {
        let record = |id: &str| json!(self.memory.get(session, id));
        let (change, touched) = match &p.change {
            Change::Save(r) => (
                json!(["save", r]),
                r.supersedes.iter().map(|id| record(id)).collect::<Vec<_>>(),
            ),
            Change::Forget(ids) => (
                json!(["forget", ids]),
                ids.iter().map(|id| record(id)).collect(),
            ),
            Change::Mark(id, to) => (json!(["mark", id, to]), vec![record(id)]),
            Change::Schedule(job) => (json!(["schedule", job]), vec![]),
        };
        let bound = json!([session, p.id, p.conversation, p.preview, change, touched]).to_string();
        ring::digest::digest(&ring::digest::SHA256, bound.as_bytes())
            .as_ref()
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect()
    }

    /// The native confirmation said yes, or no, to the proposal it showed. Only the local session's proposals are reachable,
    /// each is applied at most once, and a yes holds only for the digest that was shown.
    pub(super) fn consent(&self, id: &str, digest: &str, yes: bool) -> (u16, Value) {
        const SESSION: &str = "local";
        let refused = |why: &str| (409, json!({"error": {"message": why}}));
        let now = self.clock.now();
        let p = {
            let mut held = self
                .pending_memory
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            let Some(list) = held.get_mut(SESSION) else {
                return refused("that proposal is not waiting any more");
            };
            let Some(at) = list
                .iter()
                .position(|p| p.id == id && now.saturating_sub(p.at_ms) < PENDING_MS)
            else {
                return refused("that proposal is not waiting any more");
            };
            if yes && self.consent_digest(SESSION, &list[at]) != digest {
                return refused("what was shown is not what would be done now; look at it again");
            }
            // A one-off reminder has a time to miss. A repeating job, and a watch's first look, start as soon as agreed.
            if yes
                && matches!(&list[at].change, Change::Schedule(job) if job.kind == schedule::Kind::Reminder && job.every_days == 0 && job.next_ms <= now)
            {
                return refused("that time has passed");
            }
            list.remove(at)
        };
        self.save_pending();
        self.store.journal(
            if yes {
                "consent_given"
            } else {
                "consent_declined"
            },
            json!({"id": id}),
        );
        if !yes {
            return (200, json!({"message": "Discarded."}));
        }
        match self.apply_memory(SESSION, p.change) {
            Ok((_, said)) => (200, json!({"message": said})),
            Err(why) => refused(why),
        }
    }

    /// A button the owner pressed. It says what happened; the state is read again afterwards.
    pub(super) fn memory_act(
        &self,
        session: &str,
        verb: &str,
        id: &str,
        value: &str,
    ) -> Result<String, &'static str> {
        let now = self.clock.now();
        let take = |id: &str| {
            let mut held = self
                .pending_memory
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            let list = held.get_mut(session)?;
            let at = list
                .iter()
                .position(|p| p.id == id && now.saturating_sub(p.at_ms) < PENDING_MS)?;
            let p = list.remove(at);
            drop(held);
            self.save_pending();
            Some(p)
        };
        let done = |changed: bool, said: &str| {
            if changed {
                Ok(said.to_string())
            } else {
                Err("that is not there any more")
            }
        };
        match verb {
            // Agreeing takes the confirmation window, which checks what was shown. This socket cannot do it.
            "accept" if !self.test_approval() => {
                Err("confirm that in the confirmation window, or say \u{201c}save it\u{201d} in the conversation")
            }
            "accept" => {
                let p = take(id).ok_or("that proposal is not waiting any more")?;
                self.apply_memory(session, p.change).map(|(_, said)| said)
            }
            "reject" => done(take(id).is_some(), "Discarded."),
            "forget" => self
                .apply_memory(session, Change::Forget(vec![id.to_string()]))
                .map(|(_, said)| said),
            "correct" => {
                let old = self
                    .memory
                    .get(session, id)
                    .ok_or("that is not there any more")?;
                let value = memory::visible(value);
                let value = value.trim();
                if value.is_empty()
                    || value.chars().count() > memory::MAX_VALUE
                    || memory::secret(value)
                {
                    return Err("that value can't be saved");
                }
                let mut next = old.clone();
                (next.id, next.value, next.supersedes) = (
                    self.id(&format!("mem-{now:x}")),
                    value.to_string(),
                    Some(old.id),
                );
                (next.provenance, next.validity, next.source) = (
                    Provenance::UserInstruction,
                    Validity::Active,
                    Source {
                        kind: "application".into(),
                        id: "memory-center".into(),
                        version: None,
                        also: vec![],
                    },
                );
                if self.test_approval() {
                    return self
                        .apply_memory(session, Change::Save(Box::new(next)))
                        .map(|(_, said)| said);
                }
                // A correction is shown in full and agreed to like any other change.
                let preview = format!(
                    "Replace \u{201c}{}\u{201d} with \u{201c}{}\u{201d}?",
                    self.memory.get(session, id).map(|o| o.statement()).unwrap_or_default(),
                    next.statement()
                );
                self.pending_memory
                    .lock()
                    .unwrap_or_else(PoisonError::into_inner)
                    .entry(session.to_string())
                    .or_default()
                    .push(Pending {
                        id: next.id.clone(),
                        conversation: String::new(),
                        preview,
                        change: Change::Save(Box::new(next)),
                        at_ms: now,
                    });
                self.save_pending();
                Ok("Waiting for your confirmation.".into())
            }
            "enable" | "disable" => {
                self.memory
                    .set_enabled(session, verb == "enable")
                    .map_err(|_| "it could not be written")?;
                Ok(if verb == "enable" {
                    "Memory is on.".into()
                } else {
                    "Memory is off. What is saved stays until you forget it.".into()
                })
            }
            "pause" | "resume" | "cancel" => {
                let to = match verb {
                    "pause" => schedule::State::Paused,
                    "resume" => schedule::State::Active,
                    _ => schedule::State::Cancelled,
                };
                let changed = self.schedule.update(session, id, |j| {
                    if j.open() {
                        j.state = to
                    }
                });
                self.wake.notify_one();
                done(changed.is_some_and(|j| j.state == to), "Done.")
            }
            "dismiss" => done(self.schedule.settle_notice(session, id, None), "Dismissed."),
            "snooze" => done(
                self.schedule
                    .settle_notice(session, id, Some(now + 3_600_000)),
                "Snoozed for an hour.",
            ),
            _ => Err("not something I can do here"),
        }
    }
}

pub(super) async fn get_memory(
    State(k): State<Arc<Kernel>>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    match k.caller(q, &headers) {
        Ok(session) => Json(k.memory_state(&session)).into_response(),
        Err(r) => r,
    }
}

pub(super) async fn act_memory(
    State(k): State<Arc<Kernel>>,
    Path((verb, id)): Path<(String, String)>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
    body: Option<Json<Value>>,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let value = body
        .as_ref()
        .and_then(|b| b.0["value"].as_str())
        .unwrap_or("");
    let (ok, message) = match k.memory_act(&session, &verb, &id, value) {
        Ok(said) => (true, said),
        Err(why) => (false, format!("{why}.")),
    };
    let mut state = k.memory_state(&session);
    (state["ok"], state["message"]) = (json!(ok), json!(message));
    Json(state).into_response()
}

/// The confirmation route for tests, as for actions: it exists only in the labelled test mode.
pub(super) async fn test_consent(
    State(k): State<Arc<Kernel>>,
    Path(id): Path<String>,
    body: Option<Json<Value>>,
) -> Response {
    if !k.test_approval() {
        return (
            axum::http::StatusCode::FORBIDDEN,
            Json(json!({"error": {"message": "only the approval window can confirm"}})),
        )
            .into_response();
    }
    let digest = body
        .as_ref()
        .and_then(|b| b.0["digest"].as_str())
        .unwrap_or("")
        .to_string();
    let (status, body) = k.consent(&id, &digest, true);
    (
        axum::http::StatusCode::from_u16(status).unwrap_or(axum::http::StatusCode::CONFLICT),
        Json(body),
    )
        .into_response()
}

/// "my accountant is called Priya", "my landlord is Mr Osei": someone in the user's life and their name, briefly.
fn names_someone(words: &str) -> bool {
    const ROLES: [&str; 18] = [
        "accountant",
        "dentist",
        "doctor",
        "lawyer",
        "solicitor",
        "landlord",
        "manager",
        "boss",
        "partner",
        "wife",
        "husband",
        "sister",
        "brother",
        "mother",
        "father",
        "assistant",
        "vet",
        "plumber",
    ];
    let w: Vec<&str> = words.split(' ').collect();
    w.len() <= 8
        && matches!(w.as_slice(), ["my", role, "is", ..] | ["my", role, "name", "is", ..] if ROLES.contains(role))
        && ![
            "not", "away", "late", "busy", "here", "coming", "going", "very", "so", "a", "an",
            "the",
        ]
        .iter()
        .any(|no| w.get(3) == Some(no))
}
