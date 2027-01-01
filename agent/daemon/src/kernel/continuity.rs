//! Carrying a conversation on: picking up an earlier one by what it was about, and keeping what a spoken reply was
//! actually heard to say.
//!
//! Only words travel from an earlier conversation: what the user said, and replies Docket worded from conversation or
//! memory. An answer read from documents, mail, a page or a file is named, not repeated, because its evidence belongs to
//! the turn that read it.

use super::store::{Playback, Status, Turn};
use super::{clip, Kernel, Run};
use axum::extract::{RawQuery, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde::Deserialize;
use serde_json::json;
use std::sync::Arc;

/// The turn note that names the conversation being carried on.
const RESUMED: &str = "resumed\u{1f}";
/// Turns of the earlier conversation that stay in view, and that are quoted when it is picked up.
const CARRIED: usize = 8;
const QUOTED: usize = 3;
const MAX_SPOKEN_CHARS: usize = 4000;

/// A turn of an earlier conversation reduced to what may travel.
fn words_only(mut t: Turn) -> Turn {
    let worded = matches!(t.grounding.as_str(), "model" | "memory")
        && t.action.is_none()
        && t.source_account.is_none()
        && t.citations.is_empty();
    if !worded {
        t.answer = "(answered from a source; ask again to see it)".into();
        t.memories.clear();
    }
    t.grounding = "model".into();
    t.source_account = None;
    t.action = None;
    t.thread = None;
    t.clarification = None;
    t.settles = None;
    t.citations.clear();
    t.notes.clear();
    t.refers_to.clear();
    t
}

fn said(t: &Turn) -> bool {
    t.path != super::plan::PLAN
        && !t.unpublished
        && !t.revoked
        && !t.original.is_empty()
        && matches!(t.status, Status::Answered | Status::Abstained)
        && !t.notes.iter().any(|n| n.starts_with(RESUMED))
}

impl Kernel {
    fn earlier(&self, id: &str, session: &str) -> Vec<Turn> {
        let Some(c) = self.store.load(id).filter(|c| c.session == session) else {
            return vec![];
        };
        let mut turns: Vec<Turn> = c.turns.into_iter().filter(said).collect();
        turns.drain(..turns.len().saturating_sub(CARRIED));
        turns.into_iter().map(words_only).collect()
    }

    /// The files the document answers of a resumed conversation cited, when `turns` ends at picking it up.
    pub(super) fn resumed_files(&self, turns: &[Turn], session: &str) -> Vec<String> {
        let Some(id) = turns
            .last()
            .and_then(|t| t.notes.iter().find_map(|n| n.strip_prefix(RESUMED)))
        else {
            return vec![];
        };
        let Some(c) = self.store.load(id).filter(|c| c.session == session) else {
            return vec![];
        };
        let mut files: Vec<String> = c
            .turns
            .iter()
            .rev()
            .filter(|t| !t.unpublished && !t.revoked)
            .take(CARRIED)
            .filter(|t| t.grounding == "documents")
            .flat_map(|t| t.citations.iter().map(|c| c.source_display_name.clone()))
            .collect();
        files.sort();
        files.dedup();
        files
    }

    /// The one file a resumed conversation's answers cited. Only its name is taken: the file is found and its access
    /// checked again for the question that follows. With more than one, none is chosen.
    pub(super) fn resumed_file(&self, turns: &[Turn], session: &str) -> Option<String> {
        match self.resumed_files(turns, session).as_slice() {
            [one] => Some(one.clone()),
            _ => None,
        }
    }

    /// `turns`, with the conversation this one carries on (the last one picked up) in front of them. Read from the store
    /// each time, so what has since been deleted or forgotten is gone.
    pub(super) fn with_earlier(&self, turns: Vec<Turn>, session: &str) -> Vec<Turn> {
        let Some(id) = turns
            .iter()
            .rev()
            .find_map(|t| t.notes.iter().find_map(|n| n.strip_prefix(RESUMED)))
            .map(String::from)
        else {
            return turns;
        };
        let mut all = self.earlier(&id, session);
        all.extend(turns);
        all
    }
}

impl Run<'_> {
    /// "What were we talking about yesterday?" The earlier conversation is found by code from the words named; the model
    /// only says that one was asked for.
    pub(super) async fn resume_conversation(&mut self, turn: &mut Turn, about: &str) {
        let others: Vec<_> = self
            .k
            .store
            .list(&self.session, None)
            .into_iter()
            .filter(|s| {
                s.id != self.conv && !s.damaged && !self.k.earlier(&s.id, &self.session).is_empty()
            })
            .collect();
        let mut words = super::cognition::distinctive(about);
        // The model often leaves the subject out; what was typed still has it.
        if words.is_empty() {
            const ASKING: [&str; 14] = [
                "carry",
                "chat",
                "conversation",
                "talk",
                "talking",
                "yesterday",
                "were",
                "what",
                "continue",
                "pick",
                "back",
                "earlier",
                "last",
                "discussion",
            ];
            words = super::cognition::distinctive(&turn.original);
            words.retain(|w| !ASKING.contains(&w.as_str()) && w != "lets");
        }
        // Newest first already; among those naming the subject equally often, the newest wins.
        let found = if words.is_empty() {
            others.first()
        } else {
            let score = |id: &str, title: &str| {
                // A conversation that began by asking for another one is not about what its title names.
                let title = if title.to_lowercase().contains("carry on") {
                    ""
                } else {
                    title
                };
                let held = self
                    .k
                    .earlier(id, &self.session)
                    .iter()
                    .map(|t| format!("{} {}", t.original, t.answer))
                    .fold(title.to_string(), |a, b| a + " " + &b)
                    .to_lowercase();
                // Whole words: "rent" is not in "current".
                let held: Vec<&str> = held.split(|c: char| !c.is_alphanumeric()).collect();
                words
                    .iter()
                    .filter(|w| {
                        held.iter()
                            .any(|h| *h == w.as_str() || h.strip_suffix('s') == Some(w.as_str()))
                    })
                    .count()
            };
            others
                .iter()
                .rev()
                .map(|s| (score(&s.id, &s.title), s))
                .filter(|(n, _)| *n > 0)
                .max_by_key(|(n, _)| *n)
                .map(|(_, s)| s)
        };
        let Some(found) = found else {
            let text = if others.is_empty() {
                "I have no earlier conversation saved.".to_string()
            } else {
                format!(
                    "I can't find an earlier conversation about {}.",
                    about.trim()
                )
            };
            return self.end(turn, Status::Answered, &text);
        };
        let turns = self.k.earlier(&found.id, &self.session);
        let lines: Vec<String> = turns[turns.len().saturating_sub(QUOTED)..]
            .iter()
            .map(|t| {
                // Forgetting something erases this quotation of it too.
                turn.memories.extend(t.memories.iter().cloned());
                format!(
                    "\u{2022} You: {}\n  Me: {}",
                    clip(&t.original, 200),
                    clip(&t.answer, 300)
                )
            })
            .collect();
        turn.notes.push(format!("{RESUMED}{}", found.id));
        turn.grounding = "memory".into();
        let text = format!(
            "Picking up \u{201c}{}\u{201d} from {}. Where we left off:\n{}",
            found.title,
            super::clock::date(found.updated_ms),
            lines.join("\n")
        );
        self.end(turn, Status::Answered, &text)
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HeardAloud {
    pub conversation_id: String,
    pub request_id: String,
    /// The words that reached the speaker.
    pub spoken: String,
    /// False when playback was cut off.
    pub completed: bool,
}

/// What a voice client actually played. It only annotates the turn: nothing reads it as a request or as permission.
pub(super) async fn post_heard(
    State(k): State<Arc<Kernel>>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
    Json(h): Json<HeardAloud>,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let known = super::store::valid_id(&h.conversation_id)
        && k.store
            .load(&h.conversation_id)
            .is_some_and(|c| c.session == session);
    let mut found = false;
    if known {
        let _ = k.store.amend(&h.conversation_id, |c| {
            if let Some(t) = c.turns.iter_mut().find(|t| t.request_id == h.request_id) {
                t.playback = Some(Box::new(Playback {
                    spoken: clip(&h.spoken, MAX_SPOKEN_CHARS),
                    completed: h.completed,
                }));
                found = true;
            }
        });
    }
    if found {
        Json(json!({"recorded": true})).into_response()
    } else {
        super::error(StatusCode::NOT_FOUND, "no such turn")
    }
}
