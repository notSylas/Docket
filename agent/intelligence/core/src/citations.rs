//! Citation validation by stable evidence identity: which passages an answer really cites, and which bracketed tags name
//! nothing that was offered. A passage offered twice is one piece of evidence.

use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Offered {
    /// The stable evidence id (the content-addressed chunk id).
    pub id: String,
    pub version_id: String,
    pub label: String,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct CitationRequest {
    pub answer: String,
    pub offered: Vec<Offered>,
    pub abstention_phrase: String,
    /// The document versions this question may read; absent means unrestricted. A passage of any other version (stale or
    /// ungranted) cannot be cited.
    #[serde(default)]
    pub authorized_versions: Option<Vec<String>>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CitationResult {
    pub is_abstention: bool,
    /// Ids of the cited passages, each once, in the order offered.
    pub cited: Vec<String>,
    pub uncited: bool,
    pub unknown: Vec<String>,
}

/// Bracketed substrings with a `#` and no inner bracket: the shape of a citation tag.
fn tags(text: &str) -> BTreeSet<&str> {
    let mut out = BTreeSet::new();
    let mut open = None;
    for (at, c) in text.char_indices() {
        match c {
            '[' => open = Some(at),
            ']' => {
                if let Some(start) = open.take() {
                    if text[start..at].contains('#') {
                        out.insert(&text[start..=at]);
                    }
                }
            }
            _ => {}
        }
    }
    out
}

pub fn validate(request: &CitationRequest) -> CitationResult {
    let answer = &request.answer;
    // A label shared by two different passages identifies neither.
    let mut labels: BTreeMap<&str, BTreeSet<(&str, &str)>> = BTreeMap::new();
    let granted = |version: &String| {
        request
            .authorized_versions
            .as_ref()
            .is_none_or(|a| a.contains(version))
    };
    for o in request.offered.iter().filter(|o| granted(&o.version_id)) {
        labels
            .entry(&o.label)
            .or_default()
            .insert((&o.version_id, &o.id));
    }
    let clear = |label: &str| labels.get(label).is_some_and(|ids| ids.len() == 1);
    let mut seen = BTreeSet::new();
    let cited: Vec<String> = request
        .offered
        .iter()
        .filter(|o| clear(&o.label) && answer.contains(&o.label))
        .filter(|o| seen.insert((o.version_id.as_str(), o.id.as_str())))
        .map(|o| o.id.clone())
        .collect();
    let stripped = answer.trim();
    let is_abstention = stripped == request.abstention_phrase;
    CitationResult {
        is_abstention,
        uncited: !is_abstention && !stripped.is_empty() && cited.is_empty(),
        cited,
        unknown: tags(answer)
            .into_iter()
            .filter(|t| !clear(t))
            .map(str::to_string)
            .collect(),
    }
}
