//! Wire types for `POST /v1/imports` (capability `import.v1`): importing
//! chosen local files into the library through the existing ingestion pipeline.
//!
//! Only display names ever cross this API (never a file's absolute path or any
//! document text), and every figure is a real count of files, not a percentage.

use serde::{Deserialize, Serialize};

/// At most this many paths in one import.
pub const MAX_IMPORT_FILES: usize = 200;
/// At most this many bytes in one path string.
pub const MAX_IMPORT_PATH_BYTES: usize = 4096;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ImportRequest {
    /// Absolute paths of local files the user chose.
    pub paths: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ImportCreated {
    pub import_id: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ImportState {
    /// Checking the chosen files.
    Validating,
    /// Reading and indexing the accepted files.
    Ingesting,
    /// Cancel requested; the import is stopping.
    Cancelling,
    Succeeded,
    /// Some files are in the library, some were not accepted or failed.
    Partial,
    Failed,
    Cancelled,
}

impl ImportState {
    pub fn is_terminal(self) -> bool {
        matches!(
            self,
            Self::Succeeded | Self::Partial | Self::Failed | Self::Cancelled
        )
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ImportFileState {
    /// Accepted, waiting its turn.
    Queued,
    Processing,
    Ingested,
    /// Already in the library with identical content.
    Unchanged,
    Failed,
    /// Accepted by validation but not indexed (for example an unreadable layout).
    Skipped,
    /// Not accepted by validation.
    Rejected,
    /// The import was cancelled or stopped before this file was reached.
    Cancelled,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ImportFile {
    pub name: String,
    pub state: ImportFileState,
    /// Closed reason code for a rejected, skipped or failed file.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    /// One plain sentence a person can act on; never a path or document text.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub message: Option<String>,
    #[serde(default)]
    pub chunks: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ImportStatus {
    pub import_id: String,
    pub state: ImportState,
    pub files: Vec<ImportFile>,
    /// The library source that holds imported documents, once known.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_id: Option<String>,
    /// Set when the import itself failed (not a single file).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub message: Option<String>,
    /// Files finished (any final state) out of `files.len()`.
    pub done: u64,
    pub total: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ImportCancelResponse {
    pub import_id: String,
    pub state: ImportState,
    pub accepted: bool,
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn status_round_trips_and_omits_empty_optionals() {
        let s = ImportStatus {
            import_id: "i1".into(),
            state: ImportState::Partial,
            files: vec![ImportFile {
                name: "a.txt".into(),
                state: ImportFileState::Rejected,
                reason: Some("unsupported_type".into()),
                message: Some("Unsupported file type".into()),
                chunks: 0,
            }],
            source_id: None,
            message: None,
            done: 1,
            total: 1,
        };
        let v = serde_json::to_value(&s).unwrap();
        assert_eq!(v["state"], json!("partial"));
        assert!(v.get("source_id").is_none() && v.get("message").is_none());
        assert_eq!(serde_json::from_value::<ImportStatus>(v).unwrap(), s);
        assert!(ImportState::Cancelled.is_terminal() && !ImportState::Cancelling.is_terminal());
    }
}
