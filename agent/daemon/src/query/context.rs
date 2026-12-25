//! What a turn may read and what it refers to. The boundary is asked of the library for every turn; earlier turns only
//! help to word the search query, and are never evidence. A file the question names narrows the boundary, never widens
//! it (`intelligence/query/service.py`, `_query_signals` and `_named_source_gap`).

use super::publish::citations::ABSTENTION;
use super::publish::showable;
use super::publish::text::{is_match, re, replace_all};
use super::respond::{Outcome, Reply};
use super::retrieve::TOP_K;
use super::turn;
use docket_core::query::{
    Boundary, DocumentName, Generation, Knowledge, ModelProvider, QueryError, ScopeRequest,
};
use docket_knowledge::naming::{named_files, Named};
use docket_proto::api::Turn;
use std::collections::{BTreeMap, BTreeSet};

pub(super) const UNAVAILABLE: &str =
    "A file you named is not available to search (it was removed, replaced by a newer version, or \
is not ready), so no other file was searched.";
const DIFFERENT_FILES: &str =
    "Several different files have the name you used, so none of them was chosen. Select the \
one you mean, or rename one of them.";
const OUTSIDE: &str = "Not every file you named is inside the selected scope, so nothing was searched. Choose a wider \
scope, or name only files inside it.";
const MAX_SUGGESTIONS: usize = 3;
const TOO_MANY: &str = "Too many files were named to compare in one answer. Name fewer files, or ask about them one at a \
time.";

/// What this turn searches.
#[derive(Debug, Clone, Default)]
pub struct Focus {
    pub boundary: Boundary,
    /// Documents that must each be represented in the evidence: the files named, or the documents selected.
    pub groups: Vec<Vec<String>>,
    /// Documents the question names or the person selected, whose front matter a question about them may need.
    pub documents: Vec<String>,
}

/// Versions of each named file, by lower-cased name.
fn by_name(files: &[DocumentName]) -> BTreeMap<String, Vec<&DocumentName>> {
    let mut found: BTreeMap<String, Vec<&DocumentName>> = BTreeMap::new();
    for file in files {
        found
            .entry(file.name.to_lowercase())
            .or_default()
            .push(file);
    }
    found
}

/// One name carried by different content is not one document, in one folder source or across several: a replaced
/// version is not eligible, so two live contents under one name are two files.
fn ambiguous(versions: &[&DocumentName], allowed: &BTreeSet<&str>) -> bool {
    let contents: BTreeSet<&str> = versions
        .iter()
        .filter(|v| allowed.contains(v.version_id.as_str()))
        .map(|v| v.content_hash.as_str())
        .collect();
    contents.len() > 1
}

/// Characters to change one name into the other.
fn distance(a: &str, b: &str) -> usize {
    let b: Vec<char> = b.chars().collect();
    let mut row: Vec<usize> = (0..=b.len()).collect();
    for (i, x) in a.chars().enumerate() {
        let mut diagonal = row[0];
        row[0] = i + 1;
        for (j, y) in b.iter().enumerate() {
            let next = (diagonal + usize::from(x != *y))
                .min(row[j] + 1)
                .min(row[j + 1] + 1);
            diagonal = row[j + 1];
            row[j + 1] = next;
        }
    }
    row[b.len()]
}

/// A name the library never held: say so, with the files whose names are closest. Nothing else is searched instead.
fn never_held(
    unknown: &str,
    files: &BTreeMap<String, Vec<&DocumentName>>,
    allowed: &BTreeSet<&str>,
    selected: bool,
) -> String {
    // under a hand selection only the selected files' names are known
    let held = if selected {
        "among the selected documents"
    } else {
        "in your library"
    };
    let stem = |name: &str| name.rsplit_once('.').map_or(name, |p| p.0).to_string();
    let words = |name: &str| -> BTreeSet<String> {
        stem(name)
            .split(|c: char| !c.is_alphanumeric())
            .filter(|w| w.len() >= 4)
            .map(str::to_string)
            .collect()
    };
    let asked = words(unknown);
    let mut close: Vec<(usize, &str)> = files
        .iter()
        .filter(|(_, v)| v.iter().any(|f| allowed.contains(f.version_id.as_str())))
        .filter_map(|(name, v)| {
            let apart = distance(&stem(unknown), &stem(name));
            let near = apart <= 3 || !words(name).is_disjoint(&asked);
            near.then(|| (apart, v[0].name.as_str()))
        })
        .collect();
    close.sort_unstable();
    close.truncate(MAX_SUGGESTIONS);
    let suggested = if close.is_empty() {
        "Check the name.".to_string()
    } else {
        let names: Vec<&str> = close.iter().map(|c| c.1).collect();
        format!("Did you mean {}?", names.join(", "))
    };
    let text = format!("No file named {unknown} is {held}, so nothing was searched. {suggested}");
    if showable(&text) {
        text
    } else {
        format!("No file by that name is {held}, so nothing was searched.")
    }
}

pub(super) fn refuse<T>(text: impl Into<String>, reason: &'static str) -> Result<T, Box<Reply>> {
    Err(Box::new(
        Reply::abstain(text.into(), Outcome::InsufficientEvidence).because(reason),
    ))
}

/// The inner `Err` is the reply that says why nothing was searched.
pub async fn focus(
    knowledge: &dyn Knowledge,
    scope: &ScopeRequest,
    question: &str,
    standalone: Option<&str>,
    boundary: &Boundary,
) -> Result<Result<Focus, Box<Reply>>, QueryError> {
    let selected = matches!(scope, ScopeRequest::Documents(_));
    // Outside a hand selection the whole library's names are known, so that a file outside the scope is recognised.
    let library = match scope {
        ScopeRequest::Source(_) | ScopeRequest::Folder(_) => {
            knowledge.boundary(&ScopeRequest::All).await?
        }
        _ => boundary.clone(),
    };
    let files = knowledge.names(&library).await?;
    let unavailable = knowledge.unavailable_names().await?;
    let eligible: Vec<&str> = files.iter().map(|f| f.name.as_str()).collect();
    let ineligible: Vec<&str> = unavailable.iter().map(String::as_str).collect();
    let named: Vec<Named> = std::iter::once(question)
        .chain(standalone)
        .map(|text| named_files(text, &eligible, &ineligible))
        .collect();
    Ok(narrow(&named, &by_name(&files), boundary, selected))
}

fn narrow(
    named: &[Named],
    files: &BTreeMap<String, Vec<&DocumentName>>,
    boundary: &Boundary,
    selected: bool,
) -> Result<Focus, Box<Reply>> {
    let allowed: BTreeSet<&str> = boundary.version_ids.iter().map(String::as_str).collect();
    let versions = |name: &String| -> Vec<String> {
        files
            .get(name)
            .into_iter()
            .flatten()
            .map(|f| f.version_id.clone())
            .collect()
    };
    // What the person wrote decides. The rewrite speaks only when the question names no file, and a name it alone
    // holds that the library never had is its own invention.
    let written = named.first().filter(|n| {
        !n.available.is_empty()
            || !n.unavailable.is_empty()
            || !n.unknown.is_empty()
            || n.single.is_some()
    });
    let named: &[Named] = match written {
        Some(own) => std::slice::from_ref(own),
        None => named,
    };
    if named.iter().any(|n| !n.unavailable.is_empty()) {
        return refuse(UNAVAILABLE, "SOURCE_UNAVAILABLE");
    }
    if let Some(unknown) = written.and_then(|n| n.unknown.first()) {
        return refuse(
            never_held(unknown, files, &allowed, selected),
            "SOURCE_UNAVAILABLE",
        );
    }
    let mentioned: BTreeSet<&String> = named.iter().flat_map(|n| &n.available).collect();
    let unclear = mentioned
        .iter()
        .any(|name| files.get(*name).is_some_and(|v| ambiguous(v, &allowed)));
    if unclear {
        return refuse(DIFFERENT_FILES, "SOURCE_UNAVAILABLE");
    }
    let listed = named.iter().map(|n| &n.available).find(|a| !a.is_empty());
    let several = listed.filter(|a| a.len() >= 2);
    let chosen: Vec<&String> = match several {
        Some(names) => names.iter().collect(),
        None => named
            .iter()
            .find_map(|n| n.single.as_ref())
            .into_iter()
            .collect(),
    };
    let named_ids: Vec<String> = chosen.iter().flat_map(|n| versions(n)).collect();
    if !named_ids.is_empty() {
        let inside: Vec<String> = named_ids
            .into_iter()
            .filter(|v| allowed.contains(v.as_str()))
            .collect();
        if inside.is_empty() {
            return refuse(
                "The file you named is outside the selected scope, so nothing was searched. Choose a wider scope to \
                 search it.",
                "NO_EVIDENCE",
            );
        }
        let groups: Vec<Vec<String>> = several
            .into_iter()
            .flatten()
            .map(|n| {
                let mut group = versions(n);
                group.retain(|v| allowed.contains(v.as_str()));
                group
            })
            .collect();
        if groups.iter().any(Vec::is_empty) {
            return refuse(OUTSIDE, "NO_EVIDENCE");
        }
        if groups.len() > TOP_K {
            return refuse(TOO_MANY, "CONTEXT_BUDGET_EXCEEDED");
        }
        return Ok(Focus {
            boundary: Boundary {
                version_ids: inside.clone(),
            },
            groups,
            documents: inside,
        });
    }
    let documents = if selected {
        boundary.version_ids.clone()
    } else {
        vec![]
    };
    let groups: Vec<Vec<String>> = documents.iter().map(|v| vec![v.clone()]).collect();
    if groups.len() > TOP_K {
        return refuse(TOO_MANY, "CONTEXT_BUDGET_EXCEEDED");
    }
    Ok(Focus {
        boundary: boundary.clone(),
        groups: if groups.len() >= 2 { groups } else { vec![] },
        documents,
    })
}

const MAX_TURNS: usize = 6;
const MAX_CHARS: usize = 6000;
const MAX_REWRITE_CHARS: usize = 300;
const REWRITE_ENABLED_ENV: &str = "DOCKET_REWRITE_ENABLED";
const REWRITE_TOKENS: u32 = 128;
/// The rewrite is optional: the question as written is searched when it takes longer.
const REWRITE_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(30);
/// A question this short is read in the light of what came before.
const SELF_CONTAINED_WORDS: usize = 6;
const REWRITE_SYSTEM: &str = include_str!("prompts/rewrite.txt");

/// The most recent turns within both limits, order kept; a single oversized last turn keeps its question.
pub fn trim_history(history: &[Turn]) -> Vec<Turn> {
    let mut kept = vec![];
    let mut total = 0;
    for turn in history.iter().rev().take(MAX_TURNS) {
        let size = turn.question.chars().count() + turn.answer.chars().count();
        if total + size > MAX_CHARS {
            if kept.is_empty() {
                let room = MAX_CHARS.saturating_sub(turn.question.chars().count() + 3);
                kept.push(Turn {
                    question: turn.question.clone(),
                    answer: turn.answer.chars().take(room).collect::<String>() + "...",
                });
            }
            break;
        }
        total += size;
        kept.push(turn.clone());
    }
    kept.reverse();
    kept
}

pub fn history_block(history: &[Turn]) -> String {
    history
        .iter()
        .map(|t| format!("User: {}\nAssistant: {}", t.question, t.answer))
        .collect::<Vec<_>>()
        .join("\n")
}

/// Turns as the rewrite reads them: citation tags would pollute the search query, the earlier wording stays.
pub fn without_citations(history: &[Turn]) -> Vec<Turn> {
    let tag = re!(r"[ \t]*\[[^\[\]]*#[^\[\]]*\]");
    let clean = |text: &str| replace_all(tag, text, "").trim().to_string();
    history
        .iter()
        .map(|t| Turn {
            question: clean(&t.question),
            answer: clean(&t.answer),
        })
        .collect()
}

pub fn rewrite_prompt(history: &[Turn], question: &str) -> String {
    format!(
        "Conversation so far:\n{}\n\nLatest question: {question}\n\nStandalone search query:",
        history_block(&without_citations(history))
    )
}

/// A rewrite that can be searched for: one bounded line that is not the abstention phrase or the question itself.
pub fn usable_rewrite(reply: &str, question: &str) -> Option<String> {
    let candidate = reply.trim();
    let usable = !candidate.is_empty()
        && !candidate.contains(['\n', '\r'])
        && candidate.chars().count() <= MAX_REWRITE_CHARS
        && !candidate
            .to_lowercase()
            .contains(&ABSTENTION.to_lowercase())
        && candidate != question.trim();
    usable.then(|| candidate.to_string())
}

/// Whether the question leans on the conversation: it is short, opens like a continuation, or refers back. A longer
/// question that does neither is searched as written, without a model call.
fn leans_on_history(question: &str) -> bool {
    question.split_whitespace().count() < SELF_CONTAINED_WORDS
        || is_match(
            re!(concat!(
                r"(?i)^\s*(?:and|but|so|or|also|then|now|what about|how about|same)\b",
                r"|\b(?:it|its|that|this|these|those|they|them|their|he|she|him|his|her|there|one|ones|same|other",
                r"|others|else|again|too|instead|latter|former|above|previous|earlier|as well)\b",
            )),
            question,
        )
}

/// The follow-up as a standalone search query, or `None` when there is no history, the question stands on its own, the
/// rewrite is switched off (`DOCKET_REWRITE_ENABLED`) or the rewrite is unusable (which the turn records).
pub async fn standalone(
    model: &dyn ModelProvider,
    question: &str,
    history: &[Turn],
) -> Result<Option<String>, QueryError> {
    let enabled = std::env::var(REWRITE_ENABLED_ENV)
        .ok()
        .and_then(|v| crate::inference::boolean(&v))
        .unwrap_or(true);
    if history.is_empty() || !enabled || !leans_on_history(question) {
        return Ok(None);
    }
    let request = Generation {
        system: REWRITE_SYSTEM.to_string(),
        prompt: rewrite_prompt(history, question),
        schema: None,
        max_tokens: REWRITE_TOKENS,
    };
    let failed = |why: &str| {
        turn::note(|n| n.rewrite_failed = true);
        turn::trace("rewrite_failed", || serde_json::json!(why));
    };
    match tokio::time::timeout(REWRITE_TIMEOUT, model.generate(&request)).await {
        Ok(Ok(reply)) => {
            // a model that adds a remark after the query has still written the query
            let line = reply.trim().lines().next().unwrap_or_default().trim();
            let usable = usable_rewrite(line, question).filter(|l| !l.ends_with(':'));
            if usable.is_none() && line != question.trim() {
                failed("unusable reply");
            }
            turn::trace(
                "rewrite",
                || serde_json::json!({"reply": reply, "used": usable}),
            );
            Ok(usable)
        }
        Ok(Err(stop @ (QueryError::Cancelled | QueryError::TimedOut))) => Err(stop),
        Ok(Err(_)) => {
            failed("the model did not answer");
            Ok(None)
        }
        Err(_) => {
            failed("too slow");
            Ok(None)
        }
    }
}
