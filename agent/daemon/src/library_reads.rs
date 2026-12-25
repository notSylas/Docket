//! Library screens answered by the daemon itself when questions are (`DOCKET_QUERY_EXECUTION=rust`): the document list,
//! the source list, citation opening and the kernel's document analysis, read from the library with no worker process. The replies have the worker's
//! shape. An interrupted removal is finished first (`library_writes`); a schema migration is left to the worker.

use crate::worker::CallError;
use docket_core::query::QueryError;
use docket_knowledge::{Analysis, CitationRead, DocumentQuery};
use serde_json::Value;
use std::path::{Path, PathBuf};
use std::time::Duration;
use tracing::{info, warn};

#[derive(Debug, PartialEq, Eq)]
pub enum ReadError {
    Timeout,
    Failed,
    /// This layer cannot do it; the worker can.
    Unsupported,
}

impl ReadError {
    /// For callers that treat the reader and the worker alike.
    pub fn into_call_error(self) -> CallError {
        match self {
            Self::Timeout => CallError::Timeout,
            Self::Failed | Self::Unsupported => {
                CallError::Unavailable("library read failed".into())
            }
        }
    }
}

/// What can be read now.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReadState {
    Ready,
    /// An interrupted removal waits for another writer. Listings read as they are, as in the worker; document content is
    /// not opened until the removal is finished.
    Held,
    /// Only the worker can, after a migration or a repair.
    Worker,
}

#[derive(Debug, Clone)]
pub struct NativeReads {
    data_dir: PathBuf,
}

impl NativeReads {
    /// Native only with the native query setting and an explicitly named library, as for questions.
    pub fn from_env(data_dir: Option<&Path>) -> Option<Self> {
        let setting = std::env::var(crate::query::EXECUTION_ENV).ok()?;
        (setting.trim() == "rust")
            .then(|| data_dir.map(Self::new))
            .flatten()
    }

    pub fn new(data_dir: &Path) -> Self {
        Self {
            data_dir: data_dir.to_path_buf(),
        }
    }

    pub(crate) fn data_dir(&self) -> &Path {
        &self.data_dir
    }

    /// Finish an interrupted removal, then say what can be read.
    pub async fn state(&self) -> ReadState {
        if self.finish_pending_removals().await {
            return ReadState::Held;
        }
        match docket_knowledge::native_read_blocker(&self.data_dir) {
            None => ReadState::Ready,
            Some(reason) => {
                info!(target: "docketd::library", reason, "library read left to the worker");
                ReadState::Worker
            }
        }
    }

    async fn run(
        &self,
        limit: Duration,
        read: impl FnOnce(&Path) -> Result<Value, QueryError> + Send + 'static,
    ) -> Result<Value, ReadError> {
        let data_dir = self.data_dir.clone();
        let work = tokio::task::spawn_blocking(move || read(&data_dir));
        match tokio::time::timeout(limit, work).await {
            Err(_) => Err(ReadError::Timeout),
            Ok(Ok(Ok(value))) => Ok(value),
            Ok(Ok(Err(QueryError::Unsupported(reason)))) => {
                info!(target: "docketd::library", reason, "library read left to the worker");
                Err(ReadError::Unsupported)
            }
            // The error names a storage step, never document content.
            Ok(Ok(Err(error))) => {
                warn!(target: "docketd::library", ?error, "library read failed");
                Err(ReadError::Failed)
            }
            Ok(Err(_)) => Err(ReadError::Failed),
        }
    }

    /// `documents.list` with the parameters the API has already validated.
    pub async fn documents(&self, params: &Value, limit: Duration) -> Result<Value, ReadError> {
        let number = |name: &str| params[name].as_u64().map(|n| n as usize);
        let text = |name: &str| params[name].as_str().map(String::from);
        let request = DocumentQuery {
            source_id: text("source_id"),
            limit: number("limit"),
            offset: number("offset").unwrap_or(0),
            query: text("query"),
            ids: params["ids"].as_array().map(|ids| {
                ids.iter()
                    .filter_map(|i| i.as_str().map(String::from))
                    .collect()
            }),
        };
        self.run(limit, move |dir| {
            docket_knowledge::list_documents(dir, &request)
        })
        .await
    }

    /// `documents.analyze` with the parameters the kernel built.
    pub async fn analyze(&self, params: &Value, limit: Duration) -> Result<Value, ReadError> {
        let ids = params["ids"].as_array().map(|ids| {
            ids.iter()
                .filter_map(|i| i.as_str().map(String::from))
                .collect()
        });
        let request = match (params["mode"].as_str(), params["query"].as_str()) {
            // The worker's limit on the query.
            (Some("coverage"), Some(query)) if (1..=8000).contains(&query.chars().count()) => {
                Analysis::Coverage {
                    query: query.to_string(),
                    ids,
                }
            }
            (Some("analyze"), _) => Analysis::Observations { ids },
            _ => return Err(ReadError::Failed),
        };
        self.run(limit, move |dir| {
            docket_knowledge::analyze_documents(dir, &request)
        })
        .await
    }

    pub async fn sources(&self, limit: Duration) -> Result<Value, ReadError> {
        self.run(limit, docket_knowledge::list_sources).await
    }

    /// `evidence.get` with the parameters built from the task's grant.
    pub async fn evidence(&self, params: &Value, limit: Duration) -> Result<Value, ReadError> {
        let window = |name: &str| params[name].as_u64().map_or(1, |n| n.min(3) as u8);
        let request = CitationRead {
            chunk_id: params["chunk_id"].as_str().unwrap_or_default().to_string(),
            allowed_version_ids: params["allowed_version_ids"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|v| v.as_str().map(String::from))
                .collect(),
            before: window("before"),
            after: window("after"),
            answer_excerpt: params["answer_excerpt"].as_str().map(String::from),
        };
        self.run(limit, move |dir| {
            docket_knowledge::read_citation(dir, &request)
        })
        .await
    }
}
