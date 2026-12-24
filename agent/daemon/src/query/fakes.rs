//! In-memory library and scripted model for tests.

use docket_core::query::*;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

#[derive(Default)]
pub struct Library {
    pub passages: Vec<Passage>,
    pub tables: Vec<Table>,
    /// The authorized current versions; changed by a test to revoke access.
    pub versions: Mutex<Vec<String>>,
}

pub fn passage(chunk: &str, version: &str, text: &str) -> Passage {
    Passage {
        chunk_id: chunk.into(),
        source_id: "s1".into(),
        version_id: version.into(),
        document_id: Some("d1".into()),
        source_name: "policy.txt".into(),
        citation_label: format!("[policy.txt #{chunk}]"),
        text: text.into(),
        score: 1.0,
        page: None,
        section: None,
    }
}

impl Library {
    pub fn with(passages: Vec<Passage>) -> Self {
        let versions = passages.iter().map(|p| p.version_id.clone()).collect();
        Self {
            passages,
            tables: vec![],
            versions: Mutex::new(versions),
        }
    }
}

impl Knowledge for Library {
    fn boundary<'a>(&'a self, scope: &'a ScopeRequest) -> Pending<'a, Boundary> {
        Box::pin(async move {
            let version_ids = self.versions.lock().unwrap().clone();
            match scope {
                ScopeRequest::All => Ok(Boundary { version_ids }),
                ScopeRequest::Source(s) if s == "s1" => Ok(Boundary { version_ids }),
                _ => Err(QueryError::Unauthorized),
            }
        })
    }

    fn search<'a>(
        &'a self,
        _question: &'a str,
        _vector: Option<&'a [f32]>,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move {
            let allowed = |p: &&Passage| boundary.version_ids.contains(&p.version_id);
            Ok(self
                .passages
                .iter()
                .filter(allowed)
                .take(limit)
                .cloned()
                .collect())
        })
    }

    fn tables<'a>(&'a self, _boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
        Box::pin(async move { Ok(self.tables.iter().map(|t| t.info.clone()).collect()) })
    }

    fn table<'a>(&'a self, table_id: &'a str, _boundary: &'a Boundary) -> Pending<'a, Table> {
        Box::pin(async move {
            self.tables
                .iter()
                .find(|t| t.info.table_id == table_id)
                .cloned()
                .ok_or(QueryError::Unauthorized)
        })
    }
}

/// Replies in order; `hang` never answers.
#[derive(Default)]
pub struct Script {
    pub replies: Mutex<Vec<String>>,
    pub hang: bool,
    pub calls: AtomicUsize,
    pub prompts: Mutex<Vec<String>>,
}

impl Script {
    pub fn saying(replies: &[&str]) -> Self {
        Self {
            replies: Mutex::new(replies.iter().rev().map(|s| s.to_string()).collect()),
            ..Self::default()
        }
    }
}

impl ModelProvider for Script {
    fn embed<'a>(&'a self, _text: &'a str) -> Pending<'a, Vec<f32>> {
        Box::pin(async { Ok(vec![1.0, 0.0]) })
    }

    fn generate<'a>(&'a self, request: &'a Generation) -> Pending<'a, String> {
        Box::pin(async move {
            self.calls.fetch_add(1, Ordering::SeqCst);
            self.prompts.lock().unwrap().push(request.prompt.clone());
            if self.hang {
                std::future::pending::<()>().await;
            }
            self.replies
                .lock()
                .unwrap()
                .pop()
                .ok_or_else(|| QueryError::Model("script exhausted".into()))
        })
    }
}
