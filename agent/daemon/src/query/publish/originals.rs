//! The caveat beside a citation whose original file is no longer the indexed one. The passage is still the indexed text;
//! this says so instead of letting it pass as current. Advisory: a failed read gives no note, never an error.

use crate::query::respond::Cite;
use docket_core::query::Knowledge;
use serde_json::Value;
use std::collections::BTreeMap;

/// Chunk id to caveat, for the cited passages only.
pub async fn notes(library: &dyn Knowledge, citations: &[Cite]) -> BTreeMap<String, String> {
    let mut versions: Vec<String> = citations.iter().map(|c| c.version_id.clone()).collect();
    versions.sort();
    versions.dedup();
    if versions.is_empty() {
        return BTreeMap::new();
    }
    let found: BTreeMap<String, String> = library
        .original_notes(&versions)
        .await
        .unwrap_or_default()
        .into_iter()
        .collect();
    citations
        .iter()
        .filter_map(|c| Some((c.chunk_id.clone(), found.get(&c.version_id)?.clone())))
        .collect()
}

/// Add each note to its citation in the worker's reply shape.
pub fn annotate(reply: &mut Value, notes: &BTreeMap<String, String>) {
    let Some(citations) = reply.get_mut("citations").and_then(Value::as_array_mut) else {
        return;
    };
    for citation in citations {
        let note = citation["chunk_id"].as_str().and_then(|id| notes.get(id));
        if let Some(note) = note {
            citation["note"] = Value::from(note.clone());
        }
    }
}
