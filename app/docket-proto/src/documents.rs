//! Wire types for `GET /v1/documents` (capability `documents.v1`): a read-only,
//! document-level view of the library. Display labels and ids are separate;
//! no absolute path, version id or chunk id ever appears here.

use serde::{Deserialize, Serialize};

/// At most this many document ids in one question scope.
pub const MAX_SCOPE_DOCUMENTS: usize = 50;
/// Longest search text accepted by the daemon.
pub const MAX_DOCUMENT_QUERY_CHARS: usize = 200;
/// Longest accepted document id (they are short opaque handles).
pub const MAX_DOCUMENT_ID_CHARS: usize = 100;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DocumentStatus {
    /// Indexed and searchable.
    Ready,
    /// Still being read and indexed.
    Processing,
    /// Processing failed; see `error`.
    Failed,
    /// Its source is revoked, missing or unreachable, or the version was replaced.
    Unavailable,
    #[serde(other)]
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DocumentInfo {
    /// Stable handle for scoping a question (stays the same when the file changes).
    pub document_id: String,
    /// File name for display.
    pub name: String,
    /// Lower-case extension without the dot.
    #[serde(default)]
    pub file_type: String,
    /// Folder inside its source (never absolute); tells same-named files apart.
    #[serde(default)]
    pub relative_dir: String,
    pub source_id: String,
    pub source_name: String,
    #[serde(default)]
    pub source_status: String,
    pub status: DocumentStatus,
    #[serde(default)]
    pub version_status: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub indexed_at: Option<String>,
    /// User-safe sentence for a failed document.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
    #[serde(default)]
    pub chunks: u64,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct DocumentsResponse {
    pub documents: Vec<DocumentInfo>,
    /// Documents matching the search (all of them when there is none).
    #[serde(default)]
    pub total: u64,
    /// Every authorized document, ignoring the search (tells "no documents" from "no matches").
    #[serde(default)]
    pub library_total: u64,
    #[serde(default)]
    pub has_more: bool,
}

/// Same-shape checks for a document-scoped question (shared by daemon and tests).
pub fn valid_scope_documents(ids: &[String]) -> bool {
    !ids.is_empty()
        && ids.len() <= MAX_SCOPE_DOCUMENTS
        && ids.iter().all(|i| {
            let n = i.chars().count();
            (1..=MAX_DOCUMENT_ID_CHARS).contains(&n) && !i.contains('\0')
        })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn record_round_trips_and_unknown_status_is_tolerated() {
        let v = json!({"document_id":"doc_1","name":"a.txt","file_type":"txt","relative_dir":"x",
            "source_id":"s","source_name":"S","source_status":"active","status":"ready",
            "version_status":"ready","indexed_at":"2026-11-23T00:00:00Z","chunks":3});
        let d: DocumentInfo = serde_json::from_value(v).unwrap();
        assert_eq!(d.status, DocumentStatus::Ready);
        assert_eq!(d.error, None);
        let odd: DocumentInfo = serde_json::from_value(json!({"document_id":"d","name":"n",
            "source_id":"s","source_name":"S","status":"something_new"}))
        .unwrap();
        assert_eq!(odd.status, DocumentStatus::Unknown);
    }

    #[test]
    fn scope_ids_are_bounded() {
        assert!(valid_scope_documents(&["doc_a".into()]));
        assert!(!valid_scope_documents(&[]));
        assert!(!valid_scope_documents(&["".into()]));
        assert!(!valid_scope_documents(&["a\0b".into()]));
        assert!(!valid_scope_documents(&vec![
            "x".to_string();
            MAX_SCOPE_DOCUMENTS + 1
        ]));
        assert!(!valid_scope_documents(&[
            "x".repeat(MAX_DOCUMENT_ID_CHARS + 1)
        ]));
    }
}
