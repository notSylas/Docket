//! Library writes the daemon does itself when it reads the library itself: removing a document and finishing an
//! interrupted removal. Each runs under the library's one writer lock, so never beside a Python import; what cannot be
//! done natively is left to the worker.

use crate::library_reads::NativeReads;
use docket_core::query::QueryError;
use docket_knowledge::Removal;
use tracing::{info, warn};

impl NativeReads {
    /// `documents.remove` in the worker's reply shape; `None` when only the worker can do it and nothing was changed.
    /// The work runs to its end even if the caller stops waiting for it.
    pub async fn remove_document(&self, id: &str) -> Option<Result<serde_json::Value, ()>> {
        let (data_dir, id) = (self.data_dir().to_path_buf(), id.to_string());
        let work =
            tokio::task::spawn_blocking(move || docket_knowledge::remove_document(&data_dir, &id));
        match work.await {
            Ok(Ok(Removal::Removed {
                name,
                source_id,
                version_ids,
                original_kept,
            })) => Some(Ok(serde_json::json!({
                "outcome": "removed", "name": name, "source_id": source_id,
                "version_ids": version_ids, "original_kept": original_kept,
            }))),
            Ok(Ok(Removal::NotFound)) => Some(Ok(serde_json::json!({ "outcome": "not_found" }))),
            Ok(Ok(Removal::Busy)) => Some(Ok(serde_json::json!({ "outcome": "busy" }))),
            Ok(Err(QueryError::Unsupported(reason))) => {
                info!(target: "docketd::library", reason, "removal left to the worker");
                None
            }
            // The error names a storage step, never document content.
            Ok(Err(error)) => {
                warn!(target: "docketd::library", ?error, "removal failed");
                Some(Err(()))
            }
            Err(_) => Some(Err(())),
        }
    }

    /// An interrupted removal is finished before the library is read. `true`: another writer holds the library, so it
    /// is still pending and will be finished by a later read. A failure leaves it for the worker.
    pub async fn finish_pending_removals(&self) -> bool {
        if docket_knowledge::native_read_blocker(self.data_dir()) != Some("pending_removal") {
            return false;
        }
        let data_dir = self.data_dir().to_path_buf();
        match tokio::task::spawn_blocking(move || docket_knowledge::finish_removals(&data_dir))
            .await
        {
            Ok(Ok(Some(count))) => {
                info!(target: "docketd::library", count, "interrupted removal finished")
            }
            Ok(Ok(None)) => {
                info!(target: "docketd::library", "the library is being updated");
                return true;
            }
            Ok(Err(error)) => {
                warn!(target: "docketd::library", ?error, "an interrupted removal is still pending")
            }
            Err(_) => warn!(target: "docketd::library", "an interrupted removal is still pending"),
        }
        false
    }
}
