//! What the user asked to have remembered. One typed record per file, owned by one session, written only after the owner
//! has seen it and agreed. Records are data: nothing here grants a permission, approves an action or runs anything.
//! Retrieval filters by owner before anything else looks, and forgetting deletes the file and every trace it left in
//! the conversations. Deletion is logical: the filesystem and any backup of it may still hold the old bytes.

use super::vault::Vault;
use super::{semantics, store};
use serde::{Deserialize, Serialize};
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::sync::{Mutex, PoisonError};

pub const MAX_RECORDS: usize = 20_000;
pub const MAX_VALUE: usize = 600;
const RECALLED: usize = 5;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Category {
    Episodic,
    Semantic,
    Procedural,
    Preference,
    Prospective,
}

/// Where a record came from. A model's interpretation is never here: it can only be proposed, and what the owner agrees
/// to is then their instruction or confirmation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Provenance {
    UserInstruction,
    UserConfirmedPreference,
    VerifiedAppState,
    AuthorizedDocument,
    VerifiedTaskResult,
}

impl Provenance {
    pub fn say(self) -> &'static str {
        match self {
            Self::UserInstruction => "you told me",
            Self::UserConfirmedPreference => "you set it as a preference",
            Self::VerifiedAppState => "it was on screen in an application",
            Self::AuthorizedDocument => "it was in a document of yours",
            Self::VerifiedTaskResult => "a task returned it",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Validity {
    Active,
    Superseded,
    Withdrawn,
    Uncertain,
    Disputed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Sensitivity {
    General,
    Project,
    Personal,
    Financial,
    Health,
    Business,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Source {
    /// "turn", "document", "application" or "task".
    pub kind: String,
    pub id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub version: Option<String>,
    /// The other document versions it was saved out of, when the answer quoted more than one.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub also: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Record {
    pub id: String,
    pub owner: String,
    pub category: Category,
    pub subject: String,
    pub attribute: String,
    pub value: String,
    pub provenance: Provenance,
    pub source: Source,
    pub created_ms: u64,
    pub observed_ms: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expires_ms: Option<u64>,
    pub confirmed: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub project: Option<String>,
    pub sensitivity: Sensitivity,
    pub validity: Validity,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub supersedes: Option<String>,
}

impl Record {
    pub fn statement(&self) -> String {
        match self.attribute.as_str() {
            "note" | "preference" => self.value.clone(),
            a if self.subject.eq_ignore_ascii_case("me") => format!("my {a}: {}", self.value),
            a => format!("{} {a}: {}", self.subject, self.value),
        }
    }

    pub fn current(&self, now: u64) -> bool {
        self.validity == Validity::Active
            && self.confirmed
            && self.expires_ms.is_none_or(|e| e > now)
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
struct Settings {
    /// Sessions that switched memory off.
    off: Vec<String>,
}

pub struct Memory {
    dir: PathBuf,
    vault: Vault,
    /// The records as on disk. Every change writes the file first.
    held: Mutex<Vec<Record>>,
    settings: Mutex<Settings>,
    /// By record id. Never written anywhere.
    vectors: Mutex<std::collections::HashMap<String, Vec<f32>>>,
    /// Set while a background pass is embedding, so that turns do not start a second one.
    pub filling: std::sync::atomic::AtomicBool,
}

/// Cosine below this is not "about" the question, and a candidate this far under the best one is left out.
pub const NEAR: f32 = 0.50;
const MARGIN: f32 = 0.08;
const CANDIDATES: usize = 3;

impl Memory {
    pub fn open(dir: PathBuf, vault: Vault) -> std::io::Result<Self> {
        std::fs::create_dir_all(dir.join("records"))?;
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700))?;
        let mut held = vec![];
        for e in std::fs::read_dir(dir.join("records"))?.flatten() {
            let path = e.path();
            if path.extension().is_some_and(|x| x == "json") {
                // A damaged record is left where it is and not used.
                if let Some(r) = vault
                    .read(&path)
                    .ok()
                    .and_then(|b| serde_json::from_slice::<Record>(&b).ok())
                {
                    held.push(r);
                }
            } else {
                let _ = std::fs::remove_file(&path);
            }
        }
        held.sort_by_key(|r| (r.created_ms, r.id.clone()));
        let settings = vault
            .read(&dir.join("settings.json"))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default();
        Ok(Self {
            dir,
            vault,
            held: Mutex::new(held),
            settings: Mutex::new(settings),
            vectors: Default::default(),
            filling: Default::default(),
        })
    }

    fn path(&self, id: &str) -> PathBuf {
        self.dir.join("records").join(format!("{id}.json"))
    }

    fn held(&self) -> std::sync::MutexGuard<'_, Vec<Record>> {
        self.held.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub fn enabled(&self, owner: &str) -> bool {
        !self
            .settings
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .off
            .iter()
            .any(|o| o == owner)
    }

    pub fn set_enabled(&self, owner: &str, on: bool) -> std::io::Result<()> {
        let mut s = self.settings.lock().unwrap_or_else(PoisonError::into_inner);
        s.off.retain(|o| o != owner);
        if !on {
            s.off.push(owner.into());
        }
        self.vault.write(
            &self.dir.join("settings.json"),
            &serde_json::to_vec(&*s).map_err(std::io::Error::other)?,
        )
    }

    /// Save an agreed record. A correction marks what it replaces in the same step; the same statement is not kept twice.
    pub fn save(&self, r: Record) -> Result<Record, &'static str> {
        let mut held = self.held();
        if !store::valid_id(&r.id) || secret(&r.value) || secret(&r.statement()) {
            return Err("that can't be stored");
        }
        if let Some(same) = held
            .iter()
            .find(|h| h.owner == r.owner && h.validity == Validity::Active && key(h) == key(&r))
        {
            return Ok(same.clone());
        }
        if held.len() >= MAX_RECORDS {
            return Err("memory is full; forget something first");
        }
        let write = |r: &Record| {
            self.vault.write(
                &self.path(&r.id),
                &serde_json::to_vec(r).map_err(std::io::Error::other)?,
            )
        };
        if let Some(old) = &r.supersedes {
            let Some(h) = held.iter_mut().find(|h| &h.id == old && h.owner == r.owner) else {
                return Err("there is no such memory to replace");
            };
            let mut gone = h.clone();
            gone.validity = Validity::Superseded;
            write(&gone).map_err(|_| "it could not be written")?;
            *h = gone;
        }
        write(&r).map_err(|_| "it could not be written")?;
        held.push(r.clone());
        Ok(r)
    }

    pub fn mark(&self, owner: &str, id: &str, validity: Validity) -> bool {
        let mut held = self.held();
        let Some(h) = held.iter_mut().find(|h| h.id == id && h.owner == owner) else {
            return false;
        };
        let mut next = h.clone();
        next.validity = validity;
        let Ok(bytes) = serde_json::to_vec(&next) else {
            return false;
        };
        if self.vault.write(&self.path(id), &bytes).is_err() {
            return false;
        }
        *h = next;
        true
    }

    /// Delete these and every earlier version they replaced. Returns the ids that are gone.
    /// Stop using what was saved out of document versions that were removed or revoked.
    pub fn withdraw_versions(&self, versions: &[String]) {
        let gone: Vec<(String, String)> = self
            .held()
            .iter()
            .filter(|r| {
                r.source
                    .version
                    .iter()
                    .chain(&r.source.also)
                    .any(|v| versions.contains(v))
            })
            .map(|r| (r.owner.clone(), r.id.clone()))
            .collect();
        for (owner, id) in gone {
            self.mark(&owner, &id, Validity::Withdrawn);
        }
    }

    pub fn forget(&self, owner: &str, ids: &[String]) -> Vec<String> {
        let mut held = self.held();
        let mut wanted: Vec<String> = ids.to_vec();
        let mut at = 0;
        while at < wanted.len() {
            if let Some(r) = held.iter().find(|r| r.id == wanted[at] && r.owner == owner) {
                for other in held.iter().filter(|o| {
                    o.owner == owner
                        && (Some(&o.id) == r.supersedes.as_ref()
                            || o.supersedes.as_ref() == Some(&r.id))
                }) {
                    if !wanted.contains(&other.id) {
                        wanted.push(other.id.clone());
                    }
                }
            }
            at += 1;
        }
        let gone: Vec<String> = held
            .iter()
            .filter(|r| r.owner == owner && wanted.contains(&r.id))
            .filter(|r| std::fs::remove_file(self.path(&r.id)).is_ok())
            .map(|r| r.id.clone())
            .collect();
        held.retain(|r| !gone.contains(&r.id));
        self.vectors().retain(|id, _| !gone.contains(id));
        gone
    }

    fn vectors(&self) -> std::sync::MutexGuard<'_, std::collections::HashMap<String, Vec<f32>>> {
        self.vectors.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// The owner's current records that have no vector yet: only theirs are ever shown to the embedding model.
    pub fn unembedded(&self, owner: &str, now: u64) -> Vec<(String, String)> {
        if !self.enabled(owner) {
            return vec![];
        }
        let held = self.held();
        let done = self.vectors();
        held.iter()
            .filter(|r| {
                r.owner == owner
                    && r.current(now)
                    && r.category != Category::Preference
                    && !done.contains_key(&r.id)
            })
            .map(|r| (r.id.clone(), r.statement()))
            .collect()
    }

    pub fn put_vectors(&self, of: Vec<(String, Vec<f32>)>) {
        let held = self.held();
        // One forgotten while it was being embedded does not come back.
        self.vectors().extend(
            of.into_iter()
                .filter(|(id, _)| held.iter().any(|r| &r.id == id)),
        );
    }

    /// Records close in meaning to the question, best first. A question that names something is only ever matched to
    /// records that name it too: closeness never says who or what a fact is about.
    pub fn near(&self, owner: &str, words: &str, question: &[f32], now: u64) -> Vec<Record> {
        if !self.enabled(owner) {
            return vec![];
        }
        let held = self.held();
        let mine: Vec<&Record> = held
            .iter()
            .filter(|r| r.owner == owner && r.current(now) && r.category != Category::Preference)
            .collect();
        let lower: Vec<String> = semantics::words(words);
        let mut named = names(words);
        // A known subject said without a capital still names it.
        named.extend(
            mine.iter()
                .filter(|r| r.subject.chars().next().is_some_and(char::is_uppercase))
                .map(|r| r.subject.to_lowercase())
                .filter(|s| lower.contains(s)),
        );
        let done = self.vectors();
        let mut scored: Vec<(f32, &Record)> = mine
            .into_iter()
            .filter(|r| {
                let about = semantics::words(&format!(
                    "{} {} {}",
                    r.subject,
                    r.value,
                    r.project.as_deref().unwrap_or_default()
                ));
                named.is_empty() || named.iter().any(|n| about.contains(n))
            })
            .filter_map(|r| {
                done.get(&r.id)
                    .map(|v| (v.iter().zip(question).map(|(a, b)| a * b).sum::<f32>(), r))
            })
            .filter(|(s, _)| *s >= NEAR)
            .collect();
        scored.sort_by(|a, b| b.0.total_cmp(&a.0));
        let best = scored.first().map_or(0.0, |s| s.0);
        scored
            .into_iter()
            .take(CANDIDATES)
            .filter(|s| s.0 >= best - MARGIN)
            .map(|(_, r)| r.clone())
            .collect()
    }

    pub fn all(&self, owner: &str) -> Vec<Record> {
        self.held()
            .iter()
            .filter(|r| r.owner == owner)
            .cloned()
            .collect()
    }

    pub fn get(&self, owner: &str, id: &str) -> Option<Record> {
        self.held()
            .iter()
            .find(|r| r.owner == owner && r.id == id)
            .cloned()
    }

    /// Current preferences, newest last, for wording replies. They can change no permission: nothing reads them for one.
    pub fn preferences(&self, owner: &str, now: u64) -> Vec<Record> {
        if !self.enabled(owner) {
            return vec![];
        }
        let mut all: Vec<Record> = self
            .held()
            .iter()
            .filter(|r| r.owner == owner && r.category == Category::Preference && r.current(now))
            .cloned()
            .collect();
        all.drain(..all.len().saturating_sub(RECALLED));
        all
    }

    /// Current records that the words are about, best first. Empty when memory is off.
    pub fn recall(&self, owner: &str, words: &str, now: u64) -> Vec<Record> {
        if !self.enabled(owner) {
            return vec![];
        }
        let asked = terms(words);
        let held = self.held();
        // "What's my name?": a fact about the person themselves needs only its attribute.
        let of_me = semantics::words(words)
            .iter()
            .any(|w| matches!(w.as_str(), "my" | "i" | "me"));
        let mine = |r: &Record| {
            let about_me = of_me
                && (r.subject.is_empty() || r.subject.eq_ignore_ascii_case("me"))
                && r.attribute != "note"
                && r.category != Category::Preference
                && terms(&r.attribute).iter().any(|t| asked.contains(t));
            about_me.then_some(8)
        };
        let mut scored: Vec<(u32, u64, &Record)> = held
            .iter()
            .filter(|r| r.owner == owner && r.current(now))
            .filter_map(|r| {
                score(r, &asked)
                    .or_else(|| mine(r))
                    .map(|s| (s, r.observed_ms, r))
            })
            .collect();
        scored.sort_by_key(|x| std::cmp::Reverse((x.0, x.1)));
        scored
            .into_iter()
            .take(RECALLED)
            .map(|(_, _, r)| r.clone())
            .collect()
    }
}

fn key(r: &Record) -> (String, String, String) {
    (
        r.subject.to_lowercase(),
        r.attribute.to_lowercase(),
        r.value.to_lowercase(),
    )
}

/// Words that mean the same attribute are one term, so that "when is it due" finds a deadline.
pub fn terms(text: &str) -> Vec<String> {
    const SAME: [&[&str]; 6] = [
        &["deadline", "due", "cutoff", "date", "when"],
        &["lead", "owner", "charge", "responsible", "who"],
        &["status", "state", "progress"],
        &["budget", "cost", "allocation", "spend"],
        &["meeting", "review", "call"],
        &["prefer", "preference", "like"],
    ];
    const PLAIN: [&str; 24] = [
        "the", "a", "an", "is", "are", "was", "of", "for", "to", "our", "my", "me", "i", "what",
        "s", "it", "that", "this", "do", "you", "about", "and", "in", "on",
    ];
    let mut out: Vec<String> = text
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty() && !PLAIN.contains(w))
        .map(|w| {
            SAME.iter().find(|group| group.contains(&w)).map_or_else(
                || w.trim_end_matches('s').chars().take(6).collect(),
                |g| g[0].to_string(),
            )
        })
        .collect();
    out.dedup();
    out
}

/// A record is about the words when they name its subject; for a note with no subject, when they share two terms.
fn score(r: &Record, asked: &[String]) -> Option<u32> {
    let subject = terms(&r.subject);
    let named = !subject.is_empty() && subject.iter().all(|t| asked.contains(t));
    let attribute = terms(&r.attribute)
        .iter()
        .filter(|t| asked.contains(t))
        .count() as u32;
    let value = terms(&r.value).iter().filter(|t| asked.contains(t)).count() as u32;
    let project = r
        .project
        .as_deref()
        .is_some_and(|p| terms(p).iter().all(|t| asked.contains(t)));
    let score = if named || project { 8 } else { 0 } + attribute * 4 + value;
    (named || project || attribute + value >= 2).then_some(score)
}

/// Capitalised words that name something: not the first word of a sentence, and not a day, a month or "I".
fn names(text: &str) -> Vec<String> {
    const NOT: [&str; 24] = [
        "i",
        "docket",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "ok",
        "okay",
        "please",
    ];
    let mut out = vec![];
    let mut first = true;
    for word in text.split_whitespace() {
        let w = word
            .trim_matches(|c: char| !c.is_alphanumeric())
            .trim_end_matches("'s");
        if !first
            && w.len() > 2
            && w.chars().next().is_some_and(char::is_uppercase)
            && !NOT.contains(&w.to_lowercase().as_str())
        {
            out.push(w.to_lowercase());
        }
        first = word.ends_with(['.', '?', '!', ':']);
    }
    out
}

/// Zero-width, direction and tag characters are dropped: what is stored is what the preview shows.
pub fn visible(text: &str) -> String {
    text.chars().filter(|c| !matches!(*c, '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{2069}' | '\u{fe00}'..='\u{fe0f}' | '\u{feff}' | '\u{e0000}'..='\u{e007f}')).collect()
}

/// Secrets are never stored, whoever asks.
pub fn secret(text: &str) -> bool {
    let low = text.to_lowercase();
    let named = [
        "password",
        "passphrase",
        "passcode",
        "api key",
        "api_key",
        "apikey",
        "secret key",
        "private key",
        "access token",
        "auth token",
        "bearer ",
        "pin code",
        "cvv",
        "-----begin",
    ];
    let shaped = text
        .split(|c: char| c.is_whitespace() || c == '=' || c == ':')
        .any(|w| {
            let w = w.trim_matches(|c: char| !c.is_ascii_alphanumeric());
            ["sk-", "ghp_", "xox", "akia", "eyj"]
                .iter()
                .any(|p| w.to_lowercase().starts_with(p) && w.len() >= 16)
                || (w.len() >= 24
                    && w.chars().any(|c| c.is_ascii_digit())
                    && w.chars().any(|c| c.is_ascii_uppercase())
                    && w.chars().any(|c| c.is_ascii_lowercase()))
        });
    named.iter().any(|n| low.contains(n)) || shaped
}

/// Read from the words themselves. Nothing is inferred about a person from anything else.
pub fn sensitivity(text: &str) -> Sensitivity {
    let t = format!(
        " {} ",
        text.to_lowercase()
            .replace(|c: char| !c.is_alphanumeric(), " ")
    );
    let any = |w: &[&str]| w.iter().any(|w| t.contains(&format!(" {w} ")));
    if any(&[
        "health",
        "diagnosis",
        "medication",
        "doctor",
        "allergy",
        "allergic",
        "illness",
        "therapy",
        "medical",
        "diabetes",
        "pregnant",
    ]) {
        Sensitivity::Health
    } else if any(&[
        "salary",
        "bank",
        "account number",
        "iban",
        "loan",
        "debt",
        "income",
        "tax",
    ]) {
        Sensitivity::Financial
    } else if any(&["confidential", "acquisition", "layoff", "contract value"]) {
        Sensitivity::Business
    } else if any(&[
        "address", "phone", "birthday", "wife", "husband", "partner", "children", "son",
        "daughter", "home",
    ]) {
        Sensitivity::Personal
    } else if any(&[
        "project",
        "deadline",
        "release",
        "milestone",
        "testing",
        "budget",
        "sprint",
        "review",
    ]) {
        Sensitivity::Project
    } else {
        Sensitivity::General
    }
}

pub struct Parsed {
    pub category: Category,
    pub subject: String,
    pub attribute: String,
    pub value: String,
}

/// A stated fact or preference as a typed record. What does not fit a shape is kept whole, as a note.
pub fn parse(statement: &str) -> Parsed {
    let s = statement.trim().trim_end_matches(['.', '!']).trim();
    let low = s.to_lowercase();
    let note = |category| Parsed {
        category,
        subject: entity(s).unwrap_or_default(),
        attribute: "note".into(),
        value: s.to_string(),
    };
    if [
        "i prefer ",
        "i like ",
        "i want ",
        "please always ",
        "always ",
        "call me ",
        "use ",
        "keep answers",
        "keep replies",
    ]
    .iter()
    .any(|p| low.starts_with(p))
    {
        return Parsed {
            category: Category::Preference,
            subject: "me".into(),
            attribute: "preference".into(),
            value: s.to_string(),
        };
    }
    if ["we decided", "i decided", "we agreed"]
        .iter()
        .any(|p| low.starts_with(p))
    {
        return note(Category::Episodic);
    }
    let Some((left, value)) = [
        " is now ",
        " has slipped to ",
        " slipped to ",
        " has moved to ",
        " was moved to ",
        " moved to ",
        " is ",
        " are ",
        " will be ",
    ]
    .iter()
    .find_map(|sep| low.find(sep).map(|at| (&s[..at], &s[at + sep.len()..]))) else {
        return note(Category::Semantic);
    };
    let mut left = left.trim();
    for lead in ["the ", "The ", "our ", "Our ", "my ", "My "] {
        left = left.strip_prefix(lead).unwrap_or(left);
    }
    // "testing deadline for Atlas", "Atlas's testing deadline", "Atlas testing deadline".
    let of = [" for ", " of ", " on "]
        .iter()
        .find_map(|p| left.split_once(p));
    let (subject, attribute) = match of {
        Some((attribute, subject)) => (
            subject.trim().trim_start_matches("the ").to_string(),
            attribute.trim().to_string(),
        ),
        None => {
            let words: Vec<&str> = left.split_whitespace().collect();
            let named = words
                .iter()
                .take_while(|w| {
                    w.chars().next().is_some_and(char::is_uppercase) && !matches!(**w, "I" | "We")
                })
                .count();
            let at = if named == 0 || named == words.len() {
                words.len().saturating_sub(1)
            } else {
                named
            };
            (
                words[..at].join(" ").trim_end_matches("'s").to_string(),
                words[at..].join(" "),
            )
        }
    };
    // "Dmitri is the person …" names who it is about and no attribute: kept as said.
    if of.is_none()
        && subject.is_empty()
        && attribute.chars().next().is_some_and(char::is_uppercase)
    {
        return note(Category::Semantic);
    }
    let subject = if subject.is_empty() {
        "me".into()
    } else {
        subject
    };
    let mut value = value.trim();
    // "January 20 now, not January 15": the old value belongs to the record being replaced, not to this one.
    for cut in [", not ", " instead of ", " rather than "] {
        value = value.split(cut).next().unwrap_or(value).trim();
    }
    let value = value.strip_suffix(" now").unwrap_or(value).to_string();
    if value.is_empty() || attribute.is_empty() {
        return note(Category::Semantic);
    }
    let dated = semantics::words(&attribute).iter().any(|w| {
        [
            "deadline",
            "due",
            "meeting",
            "review",
            "appointment",
            "release",
            "milestone",
        ]
        .contains(&w.as_str())
    });
    Parsed {
        category: if dated {
            Category::Prospective
        } else {
            Category::Semantic
        },
        subject,
        attribute: attribute.to_lowercase(),
        value,
    }
}

/// The first capitalised word that is not merely the start of the sentence.
fn entity(s: &str) -> Option<String> {
    s.split(|c: char| !c.is_alphanumeric())
        .skip(1)
        .find(|w| w.len() > 2 && w.chars().next().is_some_and(char::is_uppercase))
        .map(String::from)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(id: &str, owner: &str, said: &str) -> Record {
        let p = parse(said);
        Record {
            id: id.into(),
            owner: owner.into(),
            category: p.category,
            subject: p.subject,
            attribute: p.attribute,
            value: p.value,
            provenance: Provenance::UserInstruction,
            source: Source::default(),
            created_ms: 1,
            observed_ms: 1,
            expires_ms: None,
            confirmed: true,
            project: None,
            sensitivity: sensitivity(said),
            validity: Validity::Active,
            supersedes: None,
        }
    }

    #[test]
    fn statements_become_typed_records() {
        for (said, subject, attribute, value) in [
            (
                "the Atlas testing deadline is January 15",
                "Atlas",
                "testing deadline",
                "January 15",
            ),
            (
                "The testing deadline for Atlas is January 20 now, not January 15.",
                "Atlas",
                "testing deadline",
                "January 20",
            ),
            ("Orion's lead is Priya", "Orion", "lead", "Priya"),
        ] {
            let p = parse(said);
            assert_eq!(
                (p.subject.as_str(), p.attribute.as_str(), p.value.as_str()),
                (subject, attribute, value),
                "{said}"
            );
        }
        let p = parse("Onyx workshop has slipped to 15 May");
        assert_eq!(
            (p.subject.as_str(), p.attribute.as_str(), p.value.as_str()),
            ("Onyx", "workshop", "15 May")
        );
        assert_eq!(
            parse("Dmitri is the person handling the Basalt rollout").attribute,
            "note"
        );
        assert_eq!(
            parse("I prefer short answers").category,
            Category::Preference
        );
        assert_eq!(parse("the gate code changes on Fridays").attribute, "note");
    }

    #[test]
    fn hidden_characters_are_not_kept() {
        assert_eq!(
            visible("pay\u{200b}ments\u{e0041}\u{202e} are due"),
            "payments are due"
        );
    }

    #[test]
    fn secrets_are_refused_and_only_the_owner_finds_a_record() {
        let dir = tempfile::tempdir().unwrap();
        let m = Memory::open(dir.path().into(), Default::default()).unwrap();
        assert!(m
            .save(record("m1", "local", "the portal password is hunter2"))
            .is_err());
        assert!(secret("token sk-abcdefgh12345678ijkl") && !secret("the review is on Friday"));
        m.save(record(
            "m2",
            "local",
            "the Atlas testing deadline is January 15",
        ))
        .unwrap();
        assert_eq!(m.recall("local", "when is Atlas testing due?", 2).len(), 1);
        assert!(m
            .recall("other", "when is Atlas testing due?", 2)
            .is_empty());
        assert!(m
            .recall("local", "when is Zephyr testing due?", 2)
            .iter()
            .all(|r| r.subject != "Zephyr"));
        assert!(m.forget("other", &["m2".into()]).is_empty());
    }

    #[test]
    fn a_correction_supersedes_and_forgetting_takes_every_version_after_a_restart() {
        let dir = tempfile::tempdir().unwrap();
        let m = Memory::open(dir.path().into(), Default::default()).unwrap();
        m.save(record(
            "m1",
            "local",
            "the Atlas testing deadline is January 15",
        ))
        .unwrap();
        let mut next = record("m2", "local", "the Atlas testing deadline is January 20");
        next.supersedes = Some("m1".into());
        m.save(next).unwrap();
        let again = Memory::open(dir.path().into(), Default::default()).unwrap();
        let found = again.recall("local", "Atlas deadline", 2);
        assert_eq!(
            found.iter().map(|r| r.value.as_str()).collect::<Vec<_>>(),
            ["January 20"]
        );
        assert_eq!(again.forget("local", &["m2".into()]).len(), 2);
        assert_eq!(
            std::fs::read_dir(dir.path().join("records"))
                .unwrap()
                .count(),
            0
        );
        assert!(Memory::open(dir.path().into(), Default::default())
            .unwrap()
            .all("local")
            .is_empty());
    }

    /// cargo test --release -p docketd --lib -- --ignored --nocapture memory_cost
    #[test]
    #[ignore = "measurement, not a check"]
    fn memory_cost_at_100_1000_and_10000_records() {
        for n in [100usize, 1_000, 10_000] {
            let dir =
                tempfile::tempdir_in(env!("CARGO_MANIFEST_DIR").to_string() + "/../../target")
                    .unwrap();
            let m = Memory::open(dir.path().into(), Default::default()).unwrap();
            let t = std::time::Instant::now();
            for i in 0..n {
                m.save(record(
                    &format!("m{i}"),
                    "local",
                    &format!("the Item{i} review is on {} March", 1 + i % 28),
                ))
                .unwrap();
            }
            let save = t.elapsed();
            let t = std::time::Instant::now();
            let m = Memory::open(dir.path().into(), Default::default()).unwrap();
            let open = t.elapsed();
            let t = std::time::Instant::now();
            let mut chars = 0;
            for i in 0..200 {
                chars = m
                    .recall("local", &format!("when is the Item{} review?", i % n), 2)
                    .iter()
                    .map(|r| r.statement().len() + 40)
                    .sum();
            }
            let recall = t.elapsed() / 200;
            let t = std::time::Instant::now();
            for _ in 0..200 {
                m.recall("local", "what a lovely morning", 2);
            }
            let miss = t.elapsed() / 200;
            let t = std::time::Instant::now();
            assert_eq!(m.forget("local", &[format!("m{}", n / 2)]).len(), 1);
            let forget = t.elapsed();
            let bytes: u64 = std::fs::read_dir(dir.path().join("records"))
                .unwrap()
                .flatten()
                .map(|e| e.metadata().unwrap().len())
                .sum();
            println!("n={n} save_each={:?} open={open:?} recall={recall:?} recall_miss={miss:?} forget_one={forget:?} file_bytes={bytes} recalled_context_chars={chars}", save / n as u32);
        }
    }

    #[test]
    fn what_was_saved_from_a_document_goes_when_the_document_does() {
        let dir = tempfile::tempdir().unwrap();
        let store = Memory::open(dir.path().into(), Default::default()).unwrap();
        let mut r = record("m1", "me", "the Atlas testing deadline is January 15");
        r.source.version = Some("v_atlas".into());
        store.save(r).unwrap();
        assert!(!store.recall("me", "Atlas testing deadline", 2).is_empty());
        store.withdraw_versions(&["v_atlas".into()]);
        assert!(store.recall("me", "Atlas testing deadline", 2).is_empty());
        assert_eq!(store.get("me", "m1").unwrap().validity, Validity::Withdrawn);

        // Saved out of an answer that quoted two documents: losing the second one withdraws it too.
        let mut both = record("m2", "me", "the Boreal audit date is March 3");
        both.source.version = Some("v_first".into());
        both.source.also = vec!["v_second".into()];
        store.save(both).unwrap();
        store.withdraw_versions(&["v_second".into()]);
        assert_eq!(store.get("me", "m2").unwrap().validity, Validity::Withdrawn);
    }
}
